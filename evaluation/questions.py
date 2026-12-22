"""Measure retrieval and question answering against the golden questions.

``retrieval`` needs neither a model nor a key: it checks what the search finds. Its chat messages
are all kept by a stand-in for the classifier. That is the hardest case for the search, because
noise is not removed, but it says nothing about classification. ``qa`` classifies the chat with the
real model and sends it the questions, so a message lost as noise is a failure there.
"""

from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from app.adapters import LLMClient, LocalFileSource, create_llm_client
from app.chat import ingest_chat
from app.config import ConfigurationError, Settings, load_settings
from app.ingestion import list_sources
from app.proposals import list_runs
from app.qa import answer_question
from app.retrieval import MAX_PASSAGES, search
from app.schemas import (
    AnswerStatus,
    Citation,
    Passage,
    QuestionRequest,
    QuestionResponse,
    SearchResult,
)
from evaluation.reporting import describe_code_and_labels, write_report
from evaluation.scoring import Metric, check_quotes
from evaluation.signals import CHAT_EXPORT, UNCLASSIFIED, load_predictions
from seed import MEETINGS_FOLDER, seed_meetings
from tests.dataset import load_chat, load_golden, load_segments, messages_by_id
from tests.fakes import SortingClient

TOP = 3
STAND_IN = "none, every message kept"
Place = tuple[str, str]  # source ID, and timestamp or message ID


class Case(NamedTuple):
    """One golden question with the evidence it requires."""

    id: str
    question: str
    answerable: bool
    cross_source: bool
    required: list[Place]


def load_cases(questions: Sequence[Mapping[str, Any]]) -> list[Case]:
    return [
        Case(
            question["id"],
            question["question"],
            question["answerable"],
            question["cross_source"],
            [
                (entry["source_id"], entry.get("timestamp") or entry["message_id"])
                for entry in question["evidence"]
            ],
        )
        for question in questions
    ]


def place_of(item: Passage | Citation) -> Place:
    return item.source_id, item.message_id or item.timestamp


def meeting_or_message(place: Place) -> Place:
    """Return the whole meeting, but the single message of a chat."""
    source_id, position = place
    return (source_id, "") if source_id != load_chat()["source_id"] else place


def _count(name: str, part: int, whole: int, unit: str) -> Metric:
    return Metric(name, f"{part} of {whole} {unit}", f"{whole} of {whole}", 0 < whole == part)


def _coverage_metrics(
    cases: Sequence[Case], found: Mapping[str, set[Place]], what: str
) -> list[Metric]:
    """Compare the required passages with those that were found or cited for each question."""
    places = [(case, place) for case in cases for place in case.required]
    across = [case for case in cases if case.cross_source]
    return [
        _count(
            f"Required passages {what}",
            sum(place in found[case.id] for case, place in places),
            len(places),
            "passages",
        ),
        _count(
            f"Cross-source questions, all sources {what}",
            sum(
                set(map(meeting_or_message, case.required))
                <= set(map(meeting_or_message, found[case.id]))
                for case in across
            ),
            len(across),
            "questions",
        ),
        _count(
            f"Cross-source questions, all passages {what}",
            sum(set(case.required) <= found[case.id] for case in across),
            len(across),
            "questions",
        ),
    ]


def score_retrieval(cases: Sequence[Case], results: Mapping[str, SearchResult]) -> list[Metric]:
    """Score what the search found, whatever a model would make of it."""
    answerable = [case for case in cases if case.answerable]
    # Distinct source IDs have their own ranking. It does not depend on which passages come first.
    source_hits = sum(
        bool(
            {source_id for source_id, _ in case.required}
            & {source.source_id for source in results[case.id].sources[:TOP]}
        )
        for case in answerable
    )
    every = {name: list(map(place_of, result.passages)) for name, result in results.items()}
    required = [(case, place) for case in cases for place in case.required]
    top = sum(place in every[case.id][:TOP] for case, place in required)
    exact_hits = sum(
        not set(map(meeting_or_message, case.required)).isdisjoint(
            list(dict.fromkeys(map(meeting_or_message, every[case.id])))[:TOP]
        )
        for case in answerable
    )
    return [
        _count(
            f"Correct source ID in the top {TOP} distinct source IDs",
            source_hits,
            len(answerable),
            "questions",
        ),
        Metric(
            f"Stricter: expected meeting or single message in the top {TOP}",
            f"{exact_hits} of {len(answerable)} questions",
            "reported",
            None,
        ),
        Metric(
            f"Required passages in the top {TOP} passages",
            f"{top} of {len(required)} passages",
            "reported",
            None,
        ),
        *_coverage_metrics(cases, {name: set(v) for name, v in every.items()}, "retrieved"),
    ]


def load_texts(source_id: str) -> dict[str, str]:
    """Return the original texts from the sample files, by timestamp or message ID."""
    if source_id == load_chat()["source_id"]:
        return {name: message["text"] for name, message in messages_by_id().items()}
    return {time: segment.text for time, segment in load_segments(source_id).items()}


def score_answers(cases: Sequence[Case], answers: Mapping[str, QuestionResponse]) -> list[Metric]:
    """Score the citations and the honesty of the answers. Their wording needs a human reader."""
    failed = {name for name, answer in answers.items() if answer.status is AnswerStatus.FAILED}
    unanswerable = [case for case in cases if not case.answerable]
    abstained = sum(answers[case.id].status is AnswerStatus.NOT_FOUND for case in unanswerable)
    answerable = [case for case in cases if case.answerable]
    given_up = sum(answers[case.id].status is AnswerStatus.NOT_FOUND for case in answerable)
    claims = [claim for answer in answers.values() for claim in answer.claims]
    citations = [citation for claim in claims for citation in claim.citations]
    cited = {
        name: {place_of(citation) for claim in answer.claims for citation in claim.citations}
        for name, answer in answers.items()
    }
    bad = 0
    for source_id in {citation.source_id for citation in citations}:
        check = check_quotes(
            [(place_of(c)[1], c.quote) for c in citations if c.source_id == source_id],
            load_texts(source_id),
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
            f"{given_up} of {len(answerable)}",
            "0",
            not given_up and not failed,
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
    ranks = {place_of(p): p.rank for p in reversed(result.passages)}
    parts = [
        f"{place[1]} in {place[0]}: "
        + (f"rank {ranks[place]}" if place in ranks else f"**not in the {MAX_PASSAGES} passages**")
        for place in case.required
    ]
    if not case.answerable:
        parts = [f"no evidence exists; the search found {len(result.passages)} related passages"]
    line = f"{case.id}: {'; '.join(parts)}"
    if isinstance(result, QuestionResponse):
        line += f". Status {result.status.value}: {result.answer or result.problem}"
    return line


def add_chat(database: Path, settings: Settings | None, client: LLMClient | None) -> None:
    """Ingest the sample export, unless the database already holds it.

    Without a client, a stand-in keeps every message, and the run is stored under that name.
    """
    if client is None or settings is None:
        client = SortingClient(lambda _: "question")
        settings = load_settings(environ={}, env_file=None)
        settings = settings.model_copy(update={"gemini_model": STAND_IN})
        if list_runs(database, load_chat()["source_id"]):
            return
    ingest_chat(database, LocalFileSource(CHAT_EXPORT), settings, lambda: client)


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
    add_chat(database, settings, client)
    sources = list_sources(database, limit=200).items
    predictions = load_predictions(database)
    unclassified = sum(label == UNCLASSIFIED for label in predictions.values())
    kept = len(predictions) - unclassified - sum(v == "noise" for v in predictions.values())
    classifiers = sorted({run.model for run in list_runs(database, load_chat()["source_id"])})

    cases = load_cases(load_golden()["questions"])
    results: dict[str, Any] = {}
    for case in cases:
        if settings is None or client is None:
            results[case.id] = search(database, case.question)
        else:
            request = QuestionRequest(question=case.question)
            results[case.id] = answer_question(database, request, settings, lambda: client)
            print(f"  {case.id}: {results[case.id].status.value}", flush=True)

    notes = [
        f"Measured {datetime.now(UTC).isoformat(timespec='seconds')} on {len(sources) - 1} "
        f"meetings and {kept} chat messages, without approved records.",
        f"There are only {len(sources)} distinct sources, so the top {TOP} source IDs can contain "
        "all of them. That figure shows little more than that the source was found. The stricter "
        "figures say more about the ranking.",
    ]
    if unclassified:
        notes.append(
            f"**Incomplete:** {unclassified} chat messages were not classified, so the questions "
            "that need them cannot be answered."
        )
    metrics = score_retrieval(cases, results)
    failed = False
    if suite == "qa":
        metrics += score_answers(cases, results)
        failed = any(answer.status is AnswerStatus.FAILED for answer in results.values())
    else:
        notes.append(
            "Search only: no model was asked, so this says nothing about answers or about "
            "recognizing the unanswerable question. The index settings were chosen while looking "
            "at these same questions, so results on new questions may be worse."
        )
    if any(STAND_IN in classifier for classifier in classifiers):
        notes.append(
            "**No classifier was used:** a stand-in kept every eligible chat message, noise "
            "included. This is not a measurement of M9. A real classifier removes noise, which "
            "changes the ranking, and may wrongly remove a message that a question needs."
        )
    report = {
        "title": "Question answering evaluation" if suite == "qa" else "Retrieval evaluation",
        "name": name,
        "complete": not unclassified and not failed,
        "notes": notes,
        "metrics": [metric._asdict() for metric in metrics],
        "sections": {"Questions": [f"- {describe_case(c, results[c.id])}" for c in cases]},
        "setup": describe_code_and_labels()
        | {"chat classified by": ", ".join(classifiers)}
        | ({"model": settings.model_id} if settings else {}),
        "results": {key: value.model_dump(mode="json") for key, value in results.items()},
    }
    write_report(report, results_folder / f"{suite}_{name}")
    return 0 if report["complete"] else 1
