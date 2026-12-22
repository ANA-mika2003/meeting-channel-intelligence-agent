"""Processing a stored source into pending proposals, and reading them back.

This module owns the database side of extraction: it claims a run, revalidates consent, stores the
outcome in one transaction and makes sure that nothing is proposed twice. No connection is open
while the model is working.
"""

import hashlib
import json
import sqlite3
import time
from collections import defaultdict
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import TypeAdapter

from app import ingestion
from app.adapters import FileSource, LLMClient
from app.config import ConfigurationError, Settings
from app.db import connect, transaction
from app.extraction import Extraction, ModelSession, extract_findings, load_prompts
from app.grounding import Candidate, content_words
from app.schemas import (
    EvidenceRecord,
    ExtractionRun,
    IngestionOutcome,
    MeetingUploadResult,
    Page,
    Participant,
    Payload,
    Proposal,
    ProposalDetail,
    RunStatus,
    Segment,
    SetAsideFinding,
)

EXPIRY_MARGIN_SECONDS = 60
PAYLOAD: TypeAdapter[Payload] = TypeAdapter(Payload)
PARTICIPANTS: TypeAdapter[list[Participant]] = TypeAdapter(list[Participant])


class ProcessingError(Exception):
    """A source cannot be processed now. The message is safe to return to a client."""


class SourceNotFoundError(ProcessingError):
    """There is no stored source with this ID."""


class ConsentMissingError(ProcessingError):
    """The stored source has no valid consent, so nothing may be sent to a model."""


class AlreadyRunningError(ProcessingError):
    """Another request is processing this source."""


class _Claim(NamedTuple):
    run_id: int
    is_new: bool
    source: sqlite3.Row
    covered: frozenset[int]


def ingest_and_extract(
    database_path: Path,
    metadata: FileSource,
    transcript: FileSource,
    settings: Settings,
    create_client: Callable[[], LLMClient],
) -> MeetingUploadResult:
    """Ingest a meeting and, only if it is new, extract from it.

    A stored source stays stored even if extraction is impossible or fails; it can be processed
    later with :func:`process_source`.
    """
    ingested = ingestion.ingest_meeting(database_path, metadata, transcript)
    result = MeetingUploadResult(**ingested.model_dump())
    if ingested.outcome is not IngestionOutcome.ACCEPTED or ingested.source_id is None:
        return result
    try:
        run, _ = process_source(database_path, ingested.source_id, create_client(), settings)
    except (ConfigurationError, ProcessingError) as error:
        return result.model_copy(update={"extraction_problem": f"not extracted: {error}"})
    return result.model_copy(update={"extraction": run})


def process_source(
    database_path: Path, source_id: str, client: LLMClient, settings: Settings
) -> tuple[ExtractionRun, bool]:
    """Extract proposals from a stored source. Returns the run and whether it is a new one.

    Every part of a source is processed successfully at most once. Repeating the call after success
    returns the earlier run without using the model. After a partial or failed run, only the missing
    parts are processed.

    Raises:
        SourceNotFoundError, ConsentMissingError, AlreadyRunningError
    """
    prompts = load_prompts()
    claim = _claim_run(database_path, source_id, settings, prompts.version, prompts.sha256)
    if not claim.is_new:
        with connect(database_path) as connection:
            return _load_run(connection, claim.run_id), False

    started = time.monotonic()
    session = ModelSession(client, settings, lambda: _require_consent(database_path, source_id))
    try:
        page = ingestion.list_segments(database_path, source_id, claim.source["segment_count"])
        segments = page.items if page else []
        with connect(database_path) as connection:
            stored = _load_stored_candidates(connection, source_id, segments)
        extraction = extract_findings(
            session,
            settings,
            prompts,
            PARTICIPANTS.validate_json(claim.source["participants_json"]),
            datetime.fromisoformat(claim.source["started_at"]).date(),
            segments,
            claim.covered,
            stored,
        )
        status = _status_of(extraction, bool(stored))
        return _finish_run(database_path, claim, status, extraction, session, started), True
    except Exception as error:
        # Release the claim, keep what the model answered, then let the caller see the error.
        reason = str(error) if isinstance(error, ProcessingError) else type(error).__name__
        failed = Extraction(problems=[f"processing stopped: {reason}"])
        _finish_run(database_path, claim, RunStatus.FAILED, failed, session, started)
        raise


def _status_of(extraction: Extraction, has_stored: bool) -> RunStatus:
    completed = [chunk for chunk in extraction.chunks if chunk.status == "completed"]
    if not completed:
        return RunStatus.FAILED
    clean = len(completed) == len(extraction.chunks) and not extraction.problems
    if not clean or any(chunk.dropped or chunk.problem for chunk in completed):
        return RunStatus.PARTIAL
    return RunStatus.SUCCEEDED if extraction.confirmed or has_stored else RunStatus.EMPTY


# --- Claiming and finishing a run -------------------------------------------------------------


def _claim_run(
    database_path: Path,
    source_id: str,
    settings: Settings,
    prompt_version: str,
    prompt_sha256: str,
) -> _Claim:
    """Start a run, or return the latest one if the whole source has been processed.

    Checking and inserting share one write transaction, and a unique index allows only one running
    extraction per source, so two simultaneous requests cannot both start.
    """
    now = time.time()
    with connect(database_path) as connection, transaction(connection):
        source = _require_consent_row(connection, source_id)
        connection.execute(
            "UPDATE extraction_runs SET status = 'failed', finished_at = ?,"
            " problems_json = '[\"interrupted before it finished\"]'"
            " WHERE source_id = ? AND status = 'running' AND expires_at < ?",
            (_now(), source_id, now),
        )
        runs = connection.execute(
            "SELECT run_id, status, chunks_json FROM extraction_runs WHERE source_id = ?"
            " ORDER BY run_id",
            (source_id,),
        ).fetchall()
        if any(run["status"] == "running" for run in runs):
            raise AlreadyRunningError("this source is being processed; try again later")

        covered = frozenset(
            number
            for run in runs
            for chunk in json.loads(run["chunks_json"])
            if chunk["status"] == "completed"
            for number in range(chunk["first_segment"], chunk["last_segment"] + 1)
        )
        if len(covered) == source["segment_count"]:
            return _Claim(runs[-1]["run_id"], False, source, covered)
        cursor = connection.execute(
            "INSERT INTO extraction_runs"
            " (source_id, started_at, expires_at, model, prompt_version, prompt_sha256)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                source_id,
                _now(),
                now + settings.extraction_deadline_seconds + EXPIRY_MARGIN_SECONDS,
                settings.model_id,
                prompt_version,
                prompt_sha256,
            ),
        )
        return _Claim(cursor.lastrowid or 0, True, source, covered)


def _require_consent(database_path: Path, source_id: str) -> None:
    """Read consent from storage again. Called before every single model call."""
    with connect(database_path) as connection:
        _require_consent_row(connection, source_id)


def _require_consent_row(connection: sqlite3.Connection, source_id: str) -> sqlite3.Row:
    source = connection.execute(
        "SELECT * FROM sources WHERE source_id = ?", (source_id,)
    ).fetchone()
    if source is None:
        raise SourceNotFoundError("No stored source has this ID.")
    if source["consent"] != 1:
        raise ConsentMissingError("consent is not true, so nothing was sent to the model")
    return source


def _finish_run(
    database_path: Path,
    claim: _Claim,
    status: RunStatus,
    extraction: Extraction,
    session: ModelSession,
    started: float,
) -> ExtractionRun:
    """Store model answers, proposals and the outcome together, or none of them."""
    problems = list(extraction.problems)
    with connect(database_path) as connection, transaction(connection):
        connection.executemany(
            "INSERT INTO model_calls (run_id, step, first_segment, last_segment, attempt,"
            " latency_ms, raw_output, problems_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                (claim.run_id, *call._replace(problems=_to_json(call.problems)))
                for call in session.calls
            ),
        )
        for candidate in extraction.confirmed:
            if candidate.proposal_id is None:
                _insert_proposal(connection, claim, candidate)
        for reason, candidate in extraction.set_aside:
            if candidate.proposal_id is not None:
                # A stored proposal is never changed here: a person has to decide about it.
                problems.append(f"proposal {candidate.proposal_id} may be out of date: {reason}")
        connection.execute(
            "UPDATE extraction_runs SET status = ?, finished_at = ?, duration_ms = ?,"
            " chunks_json = ?, problems_json = ?, set_aside_json = ? WHERE run_id = ?",
            (
                status.value,
                _now(),
                round((time.monotonic() - started) * 1000),
                _to_json([chunk.model_dump() for chunk in extraction.chunks]),
                _to_json(problems),
                _to_json([_set_aside(r, c).model_dump() for r, c in extraction.set_aside]),
                claim.run_id,
            ),
        )
        return _load_run(connection, claim.run_id)


def _insert_proposal(connection: sqlite3.Connection, claim: _Claim, candidate: Candidate) -> None:
    payload = candidate.payload
    main = candidate.main
    identity = [
        payload.kind,
        main.segment.segment_id,
        main.quote,
        sorted(content_words(payload.description)),
        getattr(payload, "owner", None),
    ]
    created_at = _now()
    cursor = connection.execute(
        "INSERT INTO proposals (source_id, run_id, kind, identity_sha256, original_json,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            claim.source["source_id"],
            claim.run_id,
            payload.kind,
            _sha256(_to_json(identity)),
            _to_json(candidate.originals),
            created_at,
        ),
    )
    payload_json = _to_json(payload.model_dump())
    connection.execute(
        "INSERT INTO proposal_revisions VALUES (?, 1, ?, ?, ?)",
        (cursor.lastrowid, payload_json, _sha256(payload_json), created_at),
    )
    connection.executemany(
        "INSERT INTO proposal_evidence VALUES (?, ?, ?, ?, ?)",
        (
            (
                cursor.lastrowid,
                position,
                evidence.field,
                evidence.segment.segment_id,
                evidence.quote,
            )
            for position, evidence in enumerate(candidate.evidence, start=1)
        ),
    )


def _set_aside(reason: str, candidate: Candidate) -> SetAsideFinding:
    return SetAsideFinding(
        reason=reason,
        payload=candidate.payload,
        evidence=[
            EvidenceRecord(
                field=evidence.field,
                segment_id=evidence.segment.segment_id,
                timestamp=evidence.segment.timestamp,
                speaker=evidence.segment.speaker,
                quote=evidence.quote,
            )
            for evidence in candidate.evidence
        ],
    )


def _to_json(value: Any) -> str:
    """One fixed form, so that equal values always have the same hash."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- Reading ------------------------------------------------------------------------------------


def latest_run(database_path: Path, source_id: str) -> ExtractionRun | None:
    """Return the most recent extraction of a source, or None if there has been none."""
    with connect(database_path) as connection:
        row = connection.execute(
            "SELECT max(run_id) FROM extraction_runs WHERE source_id = ?", (source_id,)
        ).fetchone()
        return None if row[0] is None else _load_run(connection, row[0])


def list_runs(database_path: Path, source_id: str) -> list[ExtractionRun]:
    """Return every extraction of a source, oldest first."""
    with connect(database_path) as connection:
        ids = connection.execute(
            "SELECT run_id FROM extraction_runs WHERE source_id = ? ORDER BY run_id", (source_id,)
        ).fetchall()
        return [_load_run(connection, row["run_id"]) for row in ids]


def _load_run(connection: sqlite3.Connection, run_id: int) -> ExtractionRun:
    row = connection.execute(
        "SELECT *, (SELECT count(*) FROM model_calls WHERE run_id = runs.run_id) AS model_calls,"
        " (SELECT count(*) FROM proposals"
        "   WHERE source_id = runs.source_id AND run_id = runs.run_id) AS proposals"
        " FROM extraction_runs AS runs WHERE run_id = ?",
        (run_id,),
    ).fetchone()
    parsed = {name: json.loads(row[f"{name}_json"]) for name in ("chunks", "problems", "set_aside")}
    return ExtractionRun.model_validate(dict(row) | parsed)


def list_proposals(
    database_path: Path, limit: int, after: int = 0, source_id: str | None = None
) -> Page[Proposal]:
    """Return proposals in the order in which they were stored, with their evidence.

    Uses two queries for a whole page, whatever its size.
    """
    with connect(database_path) as connection:
        found = _load_proposals(connection, limit + 1, after, source_id)
    items = [Proposal.model_validate(row) for row in found[:limit]]
    return Page(items=items, next_cursor=items[-1].proposal_id if len(found) > limit else None)


def get_proposal(database_path: Path, proposal_id: int) -> ProposalDetail | None:
    """Return one proposal with the model's original output, or None if it does not exist."""
    with connect(database_path) as connection:
        found = _load_proposals(connection, 1, proposal_id - 1)
        if not found or found[0]["proposal_id"] != proposal_id:
            return None
        run = connection.execute(
            "SELECT model, prompt_version FROM extraction_runs WHERE run_id = ?",
            (found[0]["run_id"],),
        ).fetchone()
    original = json.loads(found[0]["original_json"])
    return ProposalDetail.model_validate(found[0] | dict(run) | {"original_output": original})


def _load_proposals(
    connection: sqlite3.Connection, limit: int, after: int = 0, source_id: str | None = None
) -> list[dict[str, Any]]:
    """Load proposals with their current revision and evidence."""
    condition = "" if source_id is None else " AND p.source_id = :source_id"
    rows = connection.execute(
        "SELECT p.*, r.revision, r.payload_json, r.payload_sha256"  # noqa: S608 (fixed text only)
        " FROM proposals p JOIN proposal_revisions r ON r.proposal_id = p.proposal_id"
        "  AND r.revision = (SELECT max(revision) FROM proposal_revisions"
        "                     WHERE proposal_id = p.proposal_id)"
        f" WHERE p.proposal_id > :after{condition} ORDER BY p.proposal_id LIMIT :limit",
        {"after": after, "source_id": source_id, "limit": limit},
    ).fetchall()
    evidence: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in connection.execute(
        "SELECT e.*, s.start_seconds, s.speaker FROM proposal_evidence e JOIN segments s"
        " USING (segment_id) WHERE e.proposal_id IN (SELECT value FROM json_each(?))"
        " ORDER BY e.proposal_id, e.position",
        (json.dumps([row["proposal_id"] for row in rows]),),
    ):
        timestamp = ingestion.format_offset(item["start_seconds"])
        evidence[item["proposal_id"]].append(dict(item) | {"timestamp": timestamp})
    return [
        dict(row)
        | {
            "payload": PAYLOAD.validate_json(row["payload_json"]),
            "evidence": evidence[row["proposal_id"]],
        }
        for row in rows
    ]


def _load_stored_candidates(
    connection: sqlite3.Connection, source_id: str, segments: Sequence[Segment]
) -> list[Candidate]:
    """Return earlier proposals in the form used for recognizing repeats."""
    by_id = {segment.segment_id: segment for segment in segments}
    return [
        Candidate.stored(
            proposal["proposal_id"],
            proposal["payload"],
            [(e["field"], by_id[e["segment_id"]], e["quote"]) for e in proposal["evidence"]],
        )
        for proposal in _load_proposals(connection, ingestion.MAX_ROW_ID, 0, source_id)
    ]
