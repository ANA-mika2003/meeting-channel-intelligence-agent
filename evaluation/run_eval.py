"""Measure quality against the golden labels with the real pipeline.

    uv run python -m evaluation.run_eval --name baseline                      real model
    uv run python -m evaluation.run_eval --name baseline --suite retrieval    no model, no key
    uv run python -m evaluation.run_eval --name baseline --suite chat         real model
    uv run python -m evaluation.run_eval --name baseline --suite qa           real model
    uv run python -m evaluation.run_eval --name baseline --suite digest       no model, no key

The first command measures extraction. ``chat`` is in ``evaluation/signals.py``, ``digest`` in
``evaluation/digest.py``, and the other two are in ``evaluation/questions.py``. With the database of
a chat run, ``qa`` does not classify again.

The sample meetings are ingested into a separate database and processed exactly as the application
does it. Predictions are read back from storage; nothing is mocked. The report is written to
``evaluation/results/``. Only this package and the tests read the labels.

If the model was unavailable for some parts, repeat the command with ``--database`` and the printed
path: finished parts are not sent again. With a complete database this only recalculates the scores.
Without that option every run gets a new database. One that holds the records of the control cases,
or simulated ones, is refused for the other suites, and the other way round.

Exit codes: 0 measured completely, 1 incomplete or a digest target missed, 2 not executed.
"""

import argparse
import json
import statistics
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.adapters import create_llm_client
from app.config import PROJECT_ROOT, ConfigurationError, Settings, load_settings
from app.db import connect
from app.ingestion import list_sources
from app.proposals import list_proposals, list_runs, process_source
from app.schemas import ExtractionRun, Proposal, RunStatus
from evaluation.control import measure_control
from evaluation.databases import find_conflict
from evaluation.digest import measure_digest
from evaluation.questions import measure_questions
from evaluation.reporting import describe_code_and_labels
from evaluation.scoring import (
    Metric,
    Prediction,
    QuoteCheck,
    as_prediction,
    check_quotes,
    find_mentions_of_deferred,
    quotes_in,
    score,
)
from evaluation.signals import measure_chat
from seed import MEETINGS_FOLDER, seed_meetings
from tests.dataset import load_golden, load_segments

SUITES = ("extraction", "chat", "retrieval", "qa", "digest", "control")
RESULTS_FOLDER = PROJECT_ROOT / "evaluation" / "results"


def load_all_proposals(database: Path) -> list[Proposal]:
    items: list[Proposal] = []
    cursor = 0
    while True:
        page = list_proposals(database, limit=200, after=cursor)
        items += page.items
        if page.next_cursor is None:
            return items
        cursor = int(page.next_cursor)


def load_calls(database: Path) -> list[dict[str, Any]]:
    with connect(database) as connection:
        rows = connection.execute(
            "SELECT r.source_id, r.run_id, c.step, c.first_segment, c.last_segment, c.attempt,"
            " c.latency_ms, c.raw_output, c.problems_json FROM model_calls c"
            " JOIN extraction_runs r USING (run_id) ORDER BY c.call_id"
        ).fetchall()
    return [dict(row) | {"problems": json.loads(row["problems_json"])} for row in rows]


def add_up(checks: list[QuoteCheck]) -> QuoteCheck:
    return QuoteCheck(*map(sum, zip(QuoteCheck(0, 0, 0), *checks, strict=True)))


def check_stored_quotes(proposals: list[Proposal]) -> QuoteCheck:
    """Check every stored quote again, against the sample files and with the tests' own parser."""
    checks = []
    for source_id in {proposal.source_id for proposal in proposals}:
        texts = {time: segment.text for time, segment in load_segments(source_id).items()}
        claims = [
            (e.timestamp, e.quote)
            for p in proposals
            if p.source_id == source_id
            for e in p.evidence
        ]
        checks.append(check_quotes(claims, texts))
    return add_up(checks)


def check_raw_quotes(calls: list[dict[str, Any]]) -> QuoteCheck:
    """Check the quotes in every raw extraction answer, including the rejected ones."""
    checks = []
    for call in calls:
        if call["step"] != "extraction" or not call["raw_output"]:
            continue
        try:
            answer = json.loads(call["raw_output"])
        except ValueError:
            continue
        texts = {
            number: segment.text
            for number, segment in enumerate(load_segments(call["source_id"]).values(), start=1)
        }
        checks.append(check_quotes(quotes_in(answer), texts))
    return add_up(checks)


def quote_metrics(stored: QuoteCheck, raw: QuoteCheck) -> list[Metric]:
    bad = stored.wrong_segment + stored.not_found
    return [
        Metric(
            "Fabricated quotes in stored proposals",
            f"{bad} (of {stored.checked} quotes)",
            "0",
            bad == 0 and stored.checked > 0,
        ),
        Metric(
            "Invalid quotes in raw model output",
            f"{raw.wrong_segment + raw.not_found} (of {raw.checked} quotes; "
            f"{raw.not_found} not in the source, {raw.wrong_segment} with a wrong segment)",
            "reported",
            None,
        ),
    ]


def describe_setup(settings: Settings, runs: list[ExtractionRun]) -> dict[str, Any]:
    return {
        "model": sorted({run.model for run in runs}),
        "thinking_level": settings.gemini_thinking_level,
        "prompt_version": sorted({run.prompt_version for run in runs}),
        "prompt_sha256": sorted({run.prompt_sha256 for run in runs}),
        **describe_code_and_labels(),
        "chunk_target_tokens": settings.chunk_target_tokens,
        "chunk_overlap_percent": settings.chunk_overlap_percent,
        "max_attempts": settings.extraction_max_attempts,
    }


def render(report: dict[str, Any]) -> str:
    """Write the report as Markdown. Everything in it comes from the measured data."""
    setup, usage = report["setup"], report["usage"]
    lines = [f"# Extraction evaluation: {report['name']}", ""]
    if not report["complete"]:
        lines += ["> **Incomplete:** some parts were not processed, so recall is understated.", ""]
    lines += [
        f"Measured {report['measured_at']} with the real pipeline and model. The labels were "
        "written with an AI assistant and "
        + (
            "reviewed by a person."
            if setup["golden_human_reviewed"]
            else "are not reviewed by a person yet."
        ),
        "",
        "| Metric | Result | Target | Met |",
        "|---|---|---|---|",
    ]
    marks = {True: "yes", False: "**no**", None: "–"}
    lines += [
        f"| {m['name']} | {m['value']} | {m['target']} | {marks[m['met']]} |"
        for m in report["metrics"]
    ]
    lines += ["", "## Setup and cost", "", "| Item | Value |", "|---|---|"]
    for name, value in (setup | usage).items():
        lines.append(f"| {name} | {', '.join(value) if isinstance(value, list) else value} |")

    lines += [
        "",
        "## Processing",
        "",
        "| Source | Status | Segments | Attempts | Problem |",
        "|---|---|---|---|---|",
    ]
    for run in report["runs"]:
        origin = f"{run['source_id']} (run {run['run_id']}: {run['status']})"
        for chunk in run["chunks"]:
            notes = "; ".join(filter(None, [chunk["problem"], *chunk["dropped"]])) or "–"
            segments = f"{chunk['first_segment']}–{chunk['last_segment']}"
            lines.append(
                f"| {origin} | {chunk['status']} | {segments} | {chunk['attempts']} | {notes} |"
            )
        lines += [f"\nRun {run['run_id']}: {problem}\n" for problem in run["problems"]]

    for title, items in report["details"].items():
        lines += ["", f"## {title}", ""]
        lines += [f"- {item}" for item in items] or ["None."]
    return "\n".join(lines) + "\n"


def summarize(prediction: Prediction) -> str:
    payload = prediction.payload
    values = [payload[k] for k in ("owner", "due_date", "severity") if k in payload]
    first = prediction.evidence[0]
    return (
        f'{prediction.id} {prediction.kind} "{payload["description"]}" '
        f"({', '.join([*values, 'confidence ' + payload['confidence']])}) at {first['timestamp']} "
        f"in {prediction.source_id}"
    )


def build_details(
    predictions: list[Prediction], runs: list[ExtractionRun]
) -> tuple[list[Metric], dict[str, list[str]]]:
    golden = load_golden()
    metrics, matchings, forbidden = score(predictions, golden)
    missed, wrong, unmatched, borderline = [], [], [], []
    for kind, matching in matchings.items():
        for label in golden[f"{kind}s"]:
            found = matching.pairs.get(label["id"])
            if found is None:
                missed.append(f"{label['id']}: {label['what']}")
                continue
            for name in ("owner", "due_date", "severity"):
                if name in label and name in found.payload and found.payload[name] != label[name]:
                    wrong.append(
                        f"{label['id']} {name}: expected {label[name]}, got {summarize(found)}"
                    )
        repeated = {p.id: label["id"] for p, label in matching.duplicates}
        unmatched += [
            summarize(p) + (f" [repeats {repeated[p.id]}]" if p.id in repeated else "")
            for p in matching.false_positives
        ]
        borderline += [summarize(p) for p in matching.borderline]
    aside = [
        f'{f.reason}: {f.payload.kind} "{f.payload.description}" at {f.evidence[0].timestamp} '
        f"in {run.source_id}"
        for run in runs
        for f in run.set_aside
    ]
    return metrics, {
        "Missed labels": missed,
        "Wrong values in matched items": wrong,
        "Unmatched predictions (false positives)": unmatched,
        "Negative cases violated": [f"{case}: {summarize(p)}" for case, p in forbidden],
        "Acceptable extra findings (borderline)": borderline,
        "Worded like a deferred matter, to check by hand": [
            summarize(p) for p in find_mentions_of_deferred(predictions, golden)
        ],
        "Verified findings that were not proposed": aside,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--name", required=True, help="name of the report, such as baseline")
    parser.add_argument("--suite", choices=SUITES, default="extraction")
    parser.add_argument("--database", type=Path, help="continue with or rescore this database")
    options = parser.parse_args()
    now = datetime.now(UTC)
    database = (
        options.database or PROJECT_ROOT / f"var/evaluation/{now:%Y%m%d-%H%M%S}-{options.suite}.db"
    )
    try:
        application_database = load_settings().database_path
    except ConfigurationError as error:
        print(f"NOT EXECUTED: {error}")
        return 2
    if database.resolve() == application_database.resolve():
        # Several suites store simulated records, which must never mix with real ones.
        print("NOT EXECUTED: this is the database of the application. Name another one.")
        return 2
    if options.suite != "digest" and (conflict := find_conflict(database, options.suite)):
        print(f"NOT EXECUTED: {database} cannot be used for this suite, because {conflict}.")
        print("Name another database, or leave out --database to get a new one.")
        return 2
    if options.suite == "chat":
        return measure_chat(options.name, database, RESULTS_FOLDER)
    if options.suite == "control":
        return measure_control(options.name, database, RESULTS_FOLDER)
    if options.suite == "digest":
        return measure_digest(options.name, database, RESULTS_FOLDER)
    if options.suite != "extraction":
        return measure_questions(options.name, options.suite, database, RESULTS_FOLDER)
    try:
        settings = load_settings()
        client = create_llm_client(settings)
    except ConfigurationError as error:
        print(f"NOT EXECUTED: {error}")
        return 2

    print(f"Database: {database}")
    seed_meetings(database, MEETINGS_FOLDER)
    complete = True
    # The database may also hold a chat, which has its own suite.
    stored = list_sources(database, limit=200).items
    sources = [source for source in stored if source.source_type == "meeting"]
    for source in sources:
        print(f"Processing {source.source_id} ...", flush=True)
        run, is_new = process_source(database, source.source_id, client, settings)
        print(f"  {run.status} ({'new run' if is_new else 'already processed'})", flush=True)
        complete &= all(chunk.status == "completed" for chunk in run.chunks) and (
            run.status is not RunStatus.FAILED
        )

    runs = [run for source in sources for run in list_runs(database, source.source_id)]
    names = {source.source_id for source in sources}
    proposals = [p for p in load_all_proposals(database) if p.source_id in names]
    calls = [call for call in load_calls(database) if call["source_id"] in names]
    metrics, details = build_details([as_prediction(p.model_dump()) for p in proposals], runs)
    metrics += quote_metrics(check_stored_quotes(proposals), check_raw_quotes(calls))
    if not complete:  # what was not processed could still break a target
        metrics = [m._replace(met=None) if m.met else m for m in metrics]
    latencies = [call["latency_ms"] / 1000 for call in calls]
    report = {
        "name": options.name,
        "measured_at": now.isoformat(timespec="seconds"),
        "complete": complete,
        "metrics": [metric._asdict() for metric in metrics],
        "setup": describe_setup(settings, runs),
        "usage": {
            "model_calls": len(calls),
            "calls_without_usable_answer": sum(call["raw_output"] is None for call in calls),
            "corrective_or_repeated_calls": sum(call["attempt"] > 1 for call in calls),
            "total_model_seconds": round(sum(latencies), 1),
            "median_call_seconds": round(statistics.median(latencies), 1) if latencies else None,
            "slowest_call_seconds": round(max(latencies), 1) if latencies else None,
        },
        "details": details,
        "runs": [run.model_dump(mode="json") for run in runs],
        "proposals": [proposal.model_dump(mode="json") for proposal in proposals],
        "calls": calls,
    }
    RESULTS_FOLDER.mkdir(parents=True, exist_ok=True)
    target = RESULTS_FOLDER / f"extraction_{options.name}"
    target.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    target.with_suffix(".md").write_text(render(report), encoding="utf-8", newline="\n")

    for metric in metrics:
        mark = {True: "PASS", False: "FAIL", None: "    "}[metric.met]
        print(f"{mark}  {metric.name:<42} {metric.value}  [target: {metric.target}]")
    print(f"Report: {target.with_suffix('.md')}")
    if not complete:
        print(f"INCOMPLETE. Continue later with: --name {options.name} --database {database}")
    return 0 if complete else 1


if __name__ == "__main__":
    sys.exit(main())
