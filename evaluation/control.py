"""A few invented cases that check whether a fix works beyond the sample data, and not too well.

The golden labels showed which mistakes the model makes, so better results there prove little. These
two short meetings contain the same kinds of difficulty in other words: work without an owner, next
to suggestions that must not become work, and answers that need two sources, next to one that needs
a single one. It is a small check, not a benchmark.
"""

import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from app.adapters import create_llm_client
from app.config import ConfigurationError, load_settings
from app.proposals import list_proposals, process_source
from app.qa import answer_question
from app.schemas import UNSPECIFIED, Proposal, QuestionRequest, QuestionResponse
from evaluation.reporting import describe_code_and_labels, write_report
from evaluation.scoring import Metric
from seed import seed_meetings

CONTROL_FOLDER = Path(__file__).resolve().parent / "control_data"


def score_control(
    expected: Mapping[str, Any],
    proposals: list[Proposal],
    answers: Mapping[str, QuestionResponse],
) -> list[Metric]:
    """Compare what was found at each place of the meeting with what should be found there."""
    at: dict[tuple[str, str], list[Proposal]] = {}
    for proposal in proposals:
        for timestamp in {e.timestamp for e in proposal.evidence if e.field == "evidence"}:
            at.setdefault((proposal.kind, timestamp), []).append(proposal)

    ownerless = [
        any(
            p.payload.owner == p.payload.due_date == UNSPECIFIED
            and {"owner", "due_date"} <= {q.field for q in p.payload.open_questions}
            for p in at.get(("action", timestamp), [])
        )
        for timestamp in expected["ownerless_work"]
    ]
    orders = [
        {p.proposal_id for p in at.get(("action", timestamp), [])}
        for timestamp in expected["separate_actions"]
    ]
    separate = all(orders) and not set.intersection(*orders)
    risks = {
        p.proposal_id: p.payload.severity
        for timestamp in expected["one_risk"]["timestamps"]
        for p in at.get(("risk", timestamp), [])
    }
    wrong = [
        f"{timestamp} ({why})"
        for timestamp, why in expected["not_an_item"].items()
        if ("action", timestamp) in at or ("decision", timestamp) in at
    ]
    decisions = [("decision", timestamp) in at for timestamp in expected["decisions"]]
    metrics = [
        _all("Ownerless work proposed as UNSPECIFIED, with questions", ownerless),
        Metric(
            "Suggestions, deferrals and finished work proposed",
            f"{len(wrong)} of {len(expected['not_an_item'])} {', '.join(wrong)}".strip(),
            "0",
            not wrong and bool(proposals),
        ),
        Metric("Two similar actions kept apart", str(separate), "True", separate),
        _all("Decisions found", decisions),
        Metric(
            "One risk told in two places",
            ", ".join(risks.values()) or "none",
            expected["one_risk"]["severity"],
            list(risks.values()) == [expected["one_risk"]["severity"]],
        ),
    ]
    needed = [
        (answers[q["question"]], {tuple(c) for c in q["cites"]}) for q in expected["questions"]
    ]
    cited = [
        ({(c.source_id, c.timestamp) for claim in answer.claims for c in claim.citations}, wanted)
        for answer, wanted in needed
    ]
    return [
        *metrics,
        _all(
            "Answers that cite every necessary place", [wanted <= found for found, wanted in cited]
        ),
        _all("Answers that cite nothing else", [bool(f) and f <= wanted for f, wanted in cited]),
    ]


def _all(name: str, results: list[bool]) -> Metric:
    whole = len(results)
    return Metric(name, f"{sum(results)} of {whole}", f"{whole} of {whole}", all(results))


def measure_control(name: str, database: Path, results_folder: Path) -> int:
    """Run the cases with the real model and write a report. Returns ``run_eval``'s exit code."""
    try:
        settings = load_settings()
        client = create_llm_client(settings)
    except ConfigurationError as error:
        print(f"NOT EXECUTED: {error}")
        return 2
    expected = json.loads((CONTROL_FOLDER / "expected.json").read_text(encoding="utf-8"))
    seed_meetings(database, CONTROL_FOLDER / "meetings")
    run, _ = process_source(database, expected["extracted_source"], client, settings)
    proposals = [
        p
        for p in list_proposals(database, limit=200).items
        if p.source_id == expected["extracted_source"]
    ]
    answers = {
        q["question"]: answer_question(
            database, QuestionRequest(question=q["question"]), settings, lambda: client
        )
        for q in expected["questions"]
    }
    complete = all(chunk.status == "completed" for chunk in run.chunks) and all(
        answer.status.value != "failed" for answer in answers.values()
    )
    metrics = score_control(expected, proposals, answers)
    if not complete:  # what was not answered could still break a target
        metrics = [m._replace(met=None) if m.met else m for m in metrics]
    incomplete = ["**Incomplete:** the model did not answer everything, so no target is final."]
    report = {
        "title": "Independent control cases",
        "name": name,
        "complete": complete,
        "notes": [
            *([] if complete else incomplete),
            f"Measured {datetime.now(UTC).isoformat(timespec='seconds')} on two invented meetings "
            "that are not part of the sample data. The expectations were written by the AI "
            "assistant before the run and are not reviewed by a person.",
        ],
        "metrics": [metric._asdict() for metric in metrics],
        "sections": {
            "Proposals": [
                f'- {p.kind} "{p.payload.description}" at {p.evidence[0].timestamp}'
                for p in proposals
            ],
            "Set aside": [f'- {f.reason}: "{f.payload.description}"' for f in run.set_aside],
            "Answers": [
                f"- {question} {answer.status.value}: {answer.answer or answer.problem}"
                for question, answer in answers.items()
            ],
        },
        "setup": describe_code_and_labels()
        | {"model": settings.model_id, "prompt_version": run.prompt_version},
        "run": run.model_dump(mode="json"),
        "proposals": [p.model_dump(mode="json") for p in proposals],
        "answers": {q: a.model_dump(mode="json") for q, a in answers.items()},
    }
    write_report(report, results_folder / f"control_{name}")
    if not complete:
        print(
            f"INCOMPLETE. Continue later with: --suite control --name {name} --database {database}"
        )
    return 0 if complete else 1
