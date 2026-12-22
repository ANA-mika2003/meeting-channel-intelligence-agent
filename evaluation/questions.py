"""Measure retrieval and question answering against the golden questions.

``retrieval`` needs neither a model nor a key: it checks what the search finds. ``qa`` sends the
questions to the real model. Both use the stored sample sources, through the application's own code.

Some questions need chat messages, which cannot be ingested before M9. What depends on them is
listed as not evaluable. It counts neither as a success nor as a failure, and no target is reported
as met while something is missing.
"""

import hashlib
import json
import subprocess
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from app.adapters import create_llm_client
from app.config import PROJECT_ROOT, ConfigurationError, load_settings
from app.ingestion import list_sources
from app.qa import answer_question
from app.retrieval import MAX_PASSAGES, search
from app.schemas import AnswerStatus, QuestionRequest, QuestionResponse, SearchResult
from evaluation.scoring import Metric, check_quotes
from seed import MEETINGS_FOLDER, seed_meetings
from tests.dataset import DATA_DIR, load_golden, load_segments

TOP = 3
Place = tuple[str, str]  # source ID, and timestamp or message ID


class Case(NamedTuple):
    """One golden question with the evidence it requires, split by whether it is stored."""

    id: str
    question: str
    answerable: bool
    cross_source: bool
    stored: list[Place]
    missing: list[Place]

    @property
    def complete(self) -> bool:
        return self.answerable and not self.missing


def load_cases(questions: Sequence[Mapping[str, Any]], stored_sources: set[str]) -> list[Case]:
    cases = []
    for question in questions:
        places = [
            (entry["source_id"], entry.get("timestamp") or entry["message_id"])
            for entry in question["evidence"]
        ]
        cases.append(
            Case(
                question["id"],
                question["question"],
                question["answerable"],
                question["cross_source"],
                [place for place in places if place[0] in stored_sources],
                [place for place in places if place[0] not in stored_sources],
            )
        )
    return cases


def _partial(name: str, part: int, whole: int, total: int, unit: str) -> Metric:
    """A count over what can be evaluated. Its target needs all of it, so it may stay open."""
    missing = total - whole
    value = f"{part} of {whole} evaluable {unit}"
    if missing:
        value += f"; {missing} of {total} not evaluable without chat"
    met = False if part < whole else (None if missing or not whole else True)
    return Metric(name, value, f"{total} of {total}", met)


def _coverage_metrics(
    cases: Sequence[Case], found: Mapping[str, set[Place]], what: str
) -> list[Metric]:
    """Compare the required passages with those that were found or cited for each question."""
    places = [(case, place) for case in cases for place in case.stored]
    total = len(places) + sum(len(case.missing) for case in cases)
    across = [case for case in cases if case.cross_source]
    complete = [case for case in across if case.complete]
    covered = sum({p[0] for p in c.stored} <= {p[0] for p in found[c.id]} for c in complete)
    return [
        _partial(
            f"Required passages {what}",
            sum(place in found[case.id] for case, place in places),
            len(places),
            total,
            "passages",
        ),
        _partial(
            f"Cross-source questions, all sources {what}",
            covered,
            len(complete),
            len(across),
            "questions",
        ),
        _partial(
            f"Cross-source questions, all passages {what}",
            sum(set(case.stored) <= found[case.id] for case in complete),
            len(complete),
            len(across),
            "questions",
        ),
    ]


def score_retrieval(cases: Sequence[Case], results: Mapping[str, SearchResult]) -> list[Metric]:
    """Score what the search found, whatever a model would make of it."""
    answerable = [case for case in cases if case.answerable]
    evaluable = [case for case in answerable if case.stored]
    hits = sum(
        bool(
            {place[0] for place in case.stored}
            & {source.source_id for source in results[case.id].sources[:TOP]}
        )
        for case in evaluable
    )
    every = {
        name: [(p.source_id, p.timestamp) for p in result.passages]
        for name, result in results.items()
    }
    top = {name: set(places[:TOP]) for name, places in every.items()}
    stored = [(case, place) for case in cases for place in case.stored]
    return [
        _partial(
            f"Correct source in the top {TOP}",
            hits,
            len(evaluable),
            len(answerable),
            "questions",
        ),
        _partial(
            f"Required passages in the top {TOP} passages",
            sum(place in top[case.id] for case, place in stored),
            len(stored),
            len(stored) + sum(len(case.missing) for case in cases),
            "passages",
        )._replace(target="reported", met=None),
        *_coverage_metrics(cases, {name: set(v) for name, v in every.items()}, "retrieved"),
    ]


def score_answers(cases: Sequence[Case], answers: Mapping[str, QuestionResponse]) -> list[Metric]:
    """Score the citations and the honesty of the answers. Their wording needs a human reader."""
    failed = {name for name, answer in answers.items() if answer.status is AnswerStatus.FAILED}
    usable = [case for case in cases if case.id not in failed]
    unanswerable = [case for case in cases if not case.answerable]
    abstained = sum(answers[case.id].status is AnswerStatus.NOT_FOUND for case in unanswerable)
    complete = [case for case in usable if case.complete]
    claims = [claim for answer in answers.values() for claim in answer.claims]
    citations = [citation for claim in claims for citation in claim.citations]
    cited = {
        name: {(c.source_id, c.timestamp) for claim in answer.claims for c in claim.citations}
        for name, answer in answers.items()
    }
    bad = 0
    for source_id in {citation.source_id for citation in citations}:
        check = check_quotes(
            [(c.timestamp, c.quote) for c in citations if c.source_id == source_id],
            {time: segment.text for time, segment in load_segments(source_id).items()},
        )
        bad += check.wrong_segment + check.not_found
    return [
        Metric(
            "Technical failures",
            f"{len(failed)} of {len(answers)} questions",
            "0",
            not failed and bool(answers),
        ),
        Metric(
            "Unanswerable questions reported as not found",
            f"{abstained} of {len(unanswerable)}",
            f"{len(unanswerable)} of {len(unanswerable)}",
            abstained == len(unanswerable) and bool(unanswerable),
        ),
        Metric(
            "Wrongly reported as not found",
            f"{sum(answers[c.id].status is AnswerStatus.NOT_FOUND for c in complete)}"
            f" of {len(complete)} questions with complete evidence",
            "0",
            None
            if len(complete) < sum(case.answerable for case in cases)
            else all(answers[c.id].status is AnswerStatus.ANSWERED for c in complete),
        ),
        Metric(
            "Citations that are not literal source text",
            f"{bad} (of {len(citations)} citations)",
            "0",
            bad == 0 and bool(citations),
        ),
        # Failed questions stay in, with nothing cited: leaving them out would hide the failure.
        *_coverage_metrics(cases, cited, "cited"),
    ]


def describe_case(case: Case, result: SearchResult | QuestionResponse) -> str:
    """One line per question: what is required, and where the search placed it."""
    ranks = {(p.source_id, p.timestamp): p.rank for p in reversed(result.passages)}
    parts = [
        f"{place[1]} in {place[0]}: "
        + (f"rank {ranks[place]}" if place in ranks else f"**not in the {MAX_PASSAGES} passages**")
        for place in case.stored
    ] + [f"{place[1]} in {place[0]}: not evaluable, chat is not ingested" for place in case.missing]
    if not case.answerable:
        parts = [f"no evidence exists; the search found {len(result.passages)} related passages"]
    line = f"{case.id}: {'; '.join(parts)}"
    if isinstance(result, QuestionResponse):
        line += f". Status {result.status.value}: {result.answer or result.problem}"
    return line


def describe_code_and_labels() -> dict[str, Any]:
    """Identify the exact code and labels behind a report."""
    golden_bytes = (DATA_DIR / "golden.json").read_bytes()
    git = subprocess.run(  # noqa: S603
        ["git", "describe", "--always", "--dirty"],  # noqa: S607
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    return {
        "dataset_version": load_golden()["schema_version"],
        "golden_sha256": hashlib.sha256(golden_bytes.replace(b"\r\n", b"\n")).hexdigest(),
        "golden_human_reviewed": load_golden()["provenance"]["human_reviewed"],
        "code": git.stdout.strip() or "unknown",
    }


def render(report: Mapping[str, Any]) -> str:
    marks = {True: "yes", False: "**no**", None: "–"}
    lines = [
        f"# {report['title']}: {report['name']}",
        "",
        "\n\n".join(report["notes"]),
        "",
        "| Metric | Result | Target | Met |",
        "|---|---|---|---|",
        *(
            f"| {m['name']} | {m['value']} | {m['target']} | {marks[m['met']]} |"
            for m in report["metrics"]
        ),
        "",
        "## Questions",
        "",
        *(f"- {line}" for line in report["questions"]),
        "",
        "## Setup",
        "",
        "| Item | Value |",
        "|---|---|",
        *(f"| {name} | {value} |" for name, value in report["setup"].items()),
    ]
    return "\n".join(lines) + "\n"


def measure_questions(name: str, suite: str, database: Path, results_folder: Path) -> int:
    """Run one suite, write its report and return the exit code of ``run_eval``."""
    settings, client = None, None
    if suite == "qa":
        try:
            settings = load_settings()
            client = create_llm_client(settings)
        except ConfigurationError as error:
            print(f"NOT EXECUTED: {error}")
            return 2

    seed_meetings(database, MEETINGS_FOLDER)
    stored = {source.source_id for source in list_sources(database, limit=200).items}
    cases = load_cases(load_golden()["questions"], stored)
    results: dict[str, Any] = {}
    for case in cases:
        if settings is None or client is None:
            results[case.id] = search(database, case.question)
        else:
            request = QuestionRequest(question=case.question)
            results[case.id] = answer_question(database, request, settings, lambda: client)
            print(f"  {case.id}: {results[case.id].status.value}", flush=True)

    waiting = sum(bool(case.missing) for case in cases)
    notes = [
        f"Measured {datetime.now(UTC).isoformat(timespec='seconds')} on {len(stored)} meetings, "
        "without approved records."
    ]
    if waiting:
        notes.append(
            f"**Incomplete:** {waiting} of {len(cases)} questions need chat messages, which cannot "
            "be ingested before M9. This is not the full M8 evaluation."
        )
    if suite == "qa":
        metrics = score_retrieval(cases, results) + score_answers(cases, results)
        failed = any(answer.status is AnswerStatus.FAILED for answer in results.values())
    else:
        metrics = score_retrieval(cases, results)
        failed = False
        notes.append(
            "Search only: no model was asked, so this says nothing about answers or about "
            "recognizing the unanswerable question. With so few sources, finding the right one is "
            "easy; the passage figures say more. The index settings were chosen while looking at "
            "these same questions, so results on new questions may be worse."
        )
    report = {
        "title": "Question answering evaluation" if suite == "qa" else "Retrieval evaluation",
        "name": name,
        "complete": not waiting and not failed,
        "notes": notes,
        "metrics": [metric._asdict() for metric in metrics],
        "questions": [describe_case(case, results[case.id]) for case in cases],
        "setup": describe_code_and_labels() | ({"model": settings.model_id} if settings else {}),
        "results": {key: value.model_dump(mode="json") for key, value in results.items()},
    }
    results_folder.mkdir(parents=True, exist_ok=True)
    target = results_folder / f"{suite}_{name}"
    target.with_suffix(".json").write_text(
        json.dumps(report, ensure_ascii=False, indent=1) + "\n", encoding="utf-8", newline="\n"
    )
    target.with_suffix(".md").write_text(render(report), encoding="utf-8", newline="\n")
    for metric in metrics:
        mark = {True: "PASS", False: "FAIL", None: "    "}[metric.met]
        print(f"{mark}  {metric.name:<48} {metric.value}  [target: {metric.target}]")
    print(f"Report: {target.with_suffix('.md')}")
    return 0 if report["complete"] else 1
