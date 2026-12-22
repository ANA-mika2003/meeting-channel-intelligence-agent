"""Measure chat classification against the golden labels, with the real model.

    uv run python -m evaluation.run_eval --name baseline --suite chat

The sample export goes through the application's own ingestion into a separate database. Predictions
are never stored as such: a signal's class is read from the model's original output, and a message
of a completed batch that was not stored was classified as noise. A message without a valid class
counts as a miss for its true class.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel

from app.adapters import LLMClient, LocalFileSource, create_llm_client
from app.chat import ingest_chat, read_chat_export
from app.config import ConfigurationError, load_settings
from app.db import connect, initialize_database
from app.proposals import list_runs
from evaluation.reporting import describe_code_and_labels, write_report
from evaluation.scoring import Metric
from tests.dataset import DATA_DIR, load_golden

CHAT_EXPORT = DATA_DIR / "chat" / "harbor-workspace-export.json"
CLASSES = ("decision", "blocker", "question", "request", "noise")
UNCLASSIFIED = "none"
MIN_PRECISION = 0.7


class PromptRecorder:
    """Passes requests on to the real client and remembers what was sent."""

    def __init__(self, client: LLMClient) -> None:
        self._client = client
        self.prompts: list[str] = []

    def generate_structured[ResponseT: BaseModel](
        self, prompt: str, response_schema: type[ResponseT]
    ) -> ResponseT:
        self.prompts.append(prompt)
        return self._client.generate_structured(prompt, response_schema)


def load_predictions(database: Path) -> dict[str, str]:
    """Return the predicted class of every eligible message, or UNCLASSIFIED."""
    chat = read_chat_export(LocalFileSource(CHAT_EXPORT))
    source_id = chat.export.source_id
    completed = {
        number
        for run in list_runs(database, source_id)
        for batch in run.chunks
        if batch.status == "completed"
        for number in range(batch.first_segment, batch.last_segment + 1)
    }
    with connect(database) as connection:
        signals = dict(
            connection.execute(
                "SELECT m.message_id, p.original_json ->> '$[0].label' FROM chat_messages AS m"
                " JOIN proposal_evidence USING (segment_id) JOIN proposals AS p USING (proposal_id)"
                " WHERE m.source_id = ?",
                (source_id,),
            ).fetchall()
        )
    return {
        message.message_id: signals.get(
            message.message_id, "noise" if number in completed else UNCLASSIFIED
        )
        for number, message in chat.messages
    }


def score_labels(
    predictions: Mapping[str, str], labels: Sequence[Mapping[str, str]]
) -> tuple[list[Metric], Counter[tuple[str, str]]]:
    """Return the metrics and the confusion matrix, as counts of (true class, predicted class)."""
    matrix = Counter(
        (label["label"], predictions.get(label["message_id"], UNCLASSIFIED)) for label in labels
    )
    per_class, precisions = [], []
    for name in CLASSES:
        hits = matrix[name, name]
        predicted = sum(count for (_, guess), count in matrix.items() if guess == name)
        actual = sum(count for (true, _), count in matrix.items() if true == name)
        precisions.append(hits / predicted if predicted else 0.0)
        value = f"precision {_ratio(hits, predicted)}, recall {_ratio(hits, actual)}"
        per_class.append(Metric(f"Class {name}", value, "reported", None))
    mean = sum(precisions) / len(CLASSES)
    unclassified = sum(count for (_, guess), count in matrix.items() if guess == UNCLASSIFIED)
    correct = sum(matrix[name, name] for name in CLASSES)
    # Leaving out difficult messages can raise precision, so an incomplete run meets no target.
    met = mean >= MIN_PRECISION and not unclassified
    return [
        Metric(
            "Precision (mean of the five classes)", f"{mean:.2f}", f">= {MIN_PRECISION:.2f}", met
        ),
        *per_class,
        Metric("Correct labels", _ratio(correct, len(labels)), "reported", None),
        Metric("Labelled messages without a valid class", str(unclassified), "0", not unclassified),
    ], matrix


def _ratio(part: int, whole: int) -> str:
    return f"{part / whole:.2f} ({part} of {whole})" if whole else "n/a (0 cases)"


def score_retention(
    predictions: Mapping[str, str], messages: Sequence[Mapping[str, Any]]
) -> Metric:
    """Count the messages that questions depend on and that are still there after classification."""
    kept = sum(
        predictions.get(message["message_id"], UNCLASSIFIED) not in ("noise", UNCLASSIFIED)
        for message in messages
    )
    return Metric(
        "Evidence for questions that was kept",
        f"{kept} of {len(messages)}",
        f"{len(messages)} of {len(messages)}",
        kept == len(messages),
    )


def find_leaks(
    database: Path, prompts: Sequence[str], exclusion: Mapping[str, Any]
) -> tuple[list[str], Metric]:
    """Look for traces of direct messages in the whole database, its index and all prompts."""
    markers = [exclusion["channel_id"], *exclusion["message_ids"], *exclusion["leak_phrases"]]
    with connect(database) as connection:
        everything = "\n".join([*connection.iterdump(), *prompts]).casefold()
    leaks = [marker for marker in markers if marker.casefold() in everything]
    value = f"{len(leaks)} (of {len(markers)} markers, in the database and {len(prompts)} prompts)"
    return leaks, Metric("Direct-message leakage", value, "0", not leaks)


def render_matrix(matrix: Counter[tuple[str, str]]) -> list[str]:
    columns = (*CLASSES, UNCLASSIFIED)
    return [
        f"| true \\ predicted | {' | '.join(columns)} |",
        f"|---|{'---|' * len(columns)}",
        *(
            f"| {true} | {' | '.join(str(matrix[true, guess]) for guess in columns)} |"
            for true in CLASSES
        ),
    ]


def measure_chat(name: str, database: Path, results_folder: Path) -> int:
    """Classify the sample export, write the report and return the exit code of ``run_eval``."""
    try:
        settings = load_settings()
        client = PromptRecorder(create_llm_client(settings))
    except ConfigurationError as error:
        print(f"NOT EXECUTED: {error}")
        return 2

    initialize_database(database)
    result = ingest_chat(database, LocalFileSource(CHAT_EXPORT), settings, lambda: client)
    if result.classification is None:
        print(f"NOT EXECUTED: {result.outcome}: {result.classification_problem or result.reason}")
        return 2

    golden = load_golden()
    predictions = load_predictions(database)
    metrics, matrix = score_labels(predictions, golden["chat_labels"])
    metrics.append(score_retention(predictions, golden["chat_evidence_retention"]["messages"]))
    leaks, leakage = find_leaks(database, client.prompts, golden["direct_message_exclusion"])
    metrics.append(leakage)
    complete = UNCLASSIFIED not in predictions.values()
    runs = list_runs(database, result.classification.source_id)
    wrong = [
        f"- {label['message_id']}: expected {label['label']}, "
        f"got {predictions[label['message_id']]}"
        for label in golden["chat_labels"]
        if predictions[label["message_id"]] != label["label"]
    ]
    counts = Counter(predictions.values())
    notes = [
        f"Measured {datetime.now(UTC).isoformat(timespec='seconds')} with the real pipeline and "
        f"model on {len(predictions)} messages, of which {len(golden['chat_labels'])} have a "
        "label. With so few labels, one message changes a figure a lot."
    ]
    if not complete:
        notes.append("**Incomplete:** some messages have no valid class, so no target is final.")
    report = {
        "title": "Chat classification evaluation",
        "name": name,
        "complete": complete,
        "notes": notes,
        "metrics": [metric._asdict() for metric in metrics],
        "sections": {
            "Confusion matrix": render_matrix(matrix),
            "Wrong labels": wrong or ["None."],
            "All messages": [f"- {label}: {count}" for label, count in sorted(counts.items())],
            "Direct-message markers found": [f"- {marker}" for marker in leaks] or ["None."],
            "Batches": [
                f"- run {run.run_id}, messages {batch.first_segment} to {batch.last_segment}: "
                f"{batch.status} after {batch.attempts} calls. {batch.problem or ''}".rstrip()
                for run in runs
                for batch in run.chunks
            ],
        },
        "setup": describe_code_and_labels()
        | {
            "model": ", ".join(sorted({run.model for run in runs})),
            "thinking_level": settings.gemini_thinking_level,
            "prompt_version": ", ".join(sorted({run.prompt_version for run in runs})),
            "batch_messages": settings.chat_batch_messages,
            "max_attempts": settings.extraction_max_attempts,
            "model_calls": sum(run.model_calls for run in runs),
            "seconds": round(sum(run.duration_ms or 0 for run in runs) / 1000, 1),
        },
        "predictions": predictions,
    }
    write_report(report, results_folder / f"chat_{name}")
    if not complete:
        print(f"INCOMPLETE. Continue later with: --suite chat --name {name} --database {database}")
    return 0 if complete else 1
