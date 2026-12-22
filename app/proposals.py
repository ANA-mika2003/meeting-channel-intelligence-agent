"""Processing a stored source into pending proposals, and reading proposals back.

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
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import TypeAdapter

from app import ingestion
from app.adapters import FileSource, LLMClient
from app.config import ConfigurationError, Settings
from app.db import connect, transaction
from app.extraction import (
    Extraction,
    ModelCall,
    ModelSession,
    extract_findings,
    load_prompts,
)
from app.grounding import Candidate, content_words
from app.ingestion import utc_now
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
    ProposalStatus,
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
    """The stored source has no valid consent, so nothing derived from it may be used."""


class WrongSourceTypeError(ProcessingError):
    """This kind of source is processed in another way."""


class AlreadyRunningError(ProcessingError):
    """Another request is processing this source."""


class Claim(NamedTuple):
    """The right to process a source, or with ``is_new`` false, the run that already did.

    ``covered`` holds the numbers of the segments that earlier runs processed.
    """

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
        SourceNotFoundError, ConsentMissingError, WrongSourceTypeError, AlreadyRunningError
    """
    prompts = load_prompts()
    claim = claim_run(
        database_path, source_id, "meeting", settings, prompts.version, prompts.sha256
    )
    if not claim.is_new:
        with connect(database_path) as connection:
            return load_run(connection, claim.run_id), False

    started = time.monotonic()
    session = ModelSession(client, settings, lambda: check_consent(database_path, source_id))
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
        status = status_of(extraction, bool(stored))
        with connect(database_path) as connection, transaction(connection):
            return save_run(connection, claim, status, extraction, session.calls, started), True
    except Exception as error:
        # Release the claim, keep what the model answered, then let the caller see the error.
        reason = str(error) if isinstance(error, ProcessingError) else type(error).__name__
        failed = Extraction(problems=[f"processing stopped: {reason}"])
        with connect(database_path) as connection, transaction(connection):
            save_run(connection, claim, RunStatus.FAILED, failed, session.calls, started)
        raise


def status_of(extraction: Extraction, has_stored: bool) -> RunStatus:
    """Sum up a run. ``has_stored`` says that earlier runs of the source found something."""
    completed = [chunk for chunk in extraction.chunks if chunk.status == "completed"]
    if not completed:
        return RunStatus.FAILED
    clean = len(completed) == len(extraction.chunks) and not extraction.problems
    if not clean or any(chunk.dropped or chunk.problem for chunk in completed):
        return RunStatus.PARTIAL
    return RunStatus.SUCCEEDED if extraction.confirmed or has_stored else RunStatus.EMPTY


# --- Claiming and finishing a run -------------------------------------------------------------


def claim_run(
    database_path: Path,
    source_id: str,
    source_type: str,
    settings: Settings,
    prompt_version: str,
    prompt_sha256: str,
) -> Claim:
    """Start a run, or return the latest one if the whole source has been processed.

    Checking and inserting share one write transaction, and a unique index allows only one running
    extraction per source, so two simultaneous requests cannot both start.

    Raises:
        SourceNotFoundError, ConsentMissingError, WrongSourceTypeError, AlreadyRunningError
    """
    now = time.time()
    with connect(database_path) as connection, transaction(connection):
        source = require_consent(connection, source_id)
        if source["source_type"] != source_type:
            raise WrongSourceTypeError(
                "a chat export is not extracted like a meeting; upload the file again to classify "
                "what is still open"
            )
        connection.execute(
            "UPDATE extraction_runs SET status = 'failed', finished_at = ?,"
            " problems_json = '[\"interrupted before it finished\"]'"
            " WHERE source_id = ? AND status = 'running' AND expires_at < ?",
            (utc_now(), source_id, now),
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
            return Claim(runs[-1]["run_id"], False, source, covered)
        cursor = connection.execute(
            "INSERT INTO extraction_runs"
            " (source_id, started_at, expires_at, model, prompt_version, prompt_sha256)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                source_id,
                utc_now(),
                now + settings.extraction_deadline_seconds + EXPIRY_MARGIN_SECONDS,
                settings.model_id,
                prompt_version,
                prompt_sha256,
            ),
        )
        return Claim(cursor.lastrowid or 0, True, source, covered)


def check_consent(database_path: Path, source_id: str) -> None:
    """Read consent from storage again. Called before every single model call."""
    with connect(database_path) as connection:
        require_consent(connection, source_id)


def require_consent(connection: sqlite3.Connection, source_id: str) -> sqlite3.Row:
    """Return the source, after checking its consent in the caller's connection.

    Raises:
        SourceNotFoundError, ConsentMissingError
    """
    source = connection.execute(
        "SELECT *, EXISTS (SELECT 1 FROM chat_channels AS c"
        " WHERE c.source_id = sources.source_id AND c.consent <> 1) AS has_refused_channel"
        " FROM sources WHERE source_id = ?",
        (source_id,),
    ).fetchone()
    if source is None:
        raise SourceNotFoundError("No stored source has this ID.")
    if source["consent"] != 1 or source["has_refused_channel"]:
        raise ConsentMissingError("the source has no valid consent, so nothing was done")
    return source


def save_run(
    connection: sqlite3.Connection,
    claim: Claim,
    status: RunStatus,
    extraction: Extraction,
    calls: Sequence[ModelCall],
    started: float,
) -> ExtractionRun:
    """Store model answers, proposals and the outcome within the caller's transaction."""
    problems = list(extraction.problems)
    connection.executemany(
        "INSERT INTO model_calls (run_id, step, first_segment, last_segment, attempt,"
        " latency_ms, raw_output, problems_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        ((claim.run_id, *call._replace(problems=canonical_json(call.problems))) for call in calls),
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
            utc_now(),
            round((time.monotonic() - started) * 1000),
            canonical_json([chunk.model_dump() for chunk in extraction.chunks]),
            canonical_json(problems),
            canonical_json([_set_aside(r, c).model_dump() for r, c in extraction.set_aside]),
            claim.run_id,
        ),
    )
    return load_run(connection, claim.run_id)


def _insert_proposal(connection: sqlite3.Connection, claim: Claim, candidate: Candidate) -> None:
    payload = candidate.payload
    main = candidate.main
    identity = [
        payload.kind,
        main.segment.segment_id,
        main.quote,
        sorted(content_words(payload.description)),
        getattr(payload, "owner", None),
    ]
    created_at = utc_now()
    cursor = connection.execute(
        "INSERT INTO proposals (source_id, run_id, kind, identity_sha256, original_json,"
        " created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (
            claim.source["source_id"],
            claim.run_id,
            payload.kind,
            sha256_text(canonical_json(identity)),
            canonical_json(candidate.originals),
            created_at,
        ),
    )
    payload_json = canonical_json(payload.model_dump())
    connection.execute(
        "INSERT INTO proposal_revisions"
        " (proposal_id, revision, payload_json, payload_sha256, created_at)"
        " VALUES (?, 1, ?, ?, ?)",
        (cursor.lastrowid, payload_json, sha256_text(payload_json), created_at),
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


def canonical_json(value: Any) -> str:
    """One fixed form, so that equal values always have the same hash."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_text(text: str) -> str:
    """Return the SHA-256 hash of a text as hexadecimal digits."""
    return hashlib.sha256(text.encode()).hexdigest()


# --- Reading ------------------------------------------------------------------------------------


def latest_run(database_path: Path, source_id: str) -> ExtractionRun | None:
    """Return the most recent extraction of a source, or None if there has been none."""
    with connect(database_path) as connection:
        row = connection.execute(
            "SELECT max(run_id) FROM extraction_runs WHERE source_id = ?", (source_id,)
        ).fetchone()
        return None if row[0] is None else load_run(connection, row[0])


def list_runs(database_path: Path, source_id: str) -> list[ExtractionRun]:
    """Return every extraction of a source, oldest first."""
    with connect(database_path) as connection:
        ids = connection.execute(
            "SELECT run_id FROM extraction_runs WHERE source_id = ? ORDER BY run_id", (source_id,)
        ).fetchall()
        return [load_run(connection, row["run_id"]) for row in ids]


def load_run(connection: sqlite3.Connection, run_id: int) -> ExtractionRun:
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
    database_path: Path,
    limit: int,
    after: int = 0,
    source_id: str | None = None,
    status: ProposalStatus | None = None,
) -> Page[Proposal]:
    """Return proposals in the order in which they were stored, with their evidence.

    Uses two queries for a whole page, whatever its size.
    """
    with connect(database_path) as connection:
        found = _load_proposals(connection, limit + 1, after, source_id, status)
    items = [Proposal.model_validate(row) for row in found[:limit]]
    return Page(items=items, next_cursor=items[-1].proposal_id if len(found) > limit else None)


def get_proposal(database_path: Path, proposal_id: int) -> ProposalDetail | None:
    """Return one proposal with its origin and history, or None if it does not exist."""
    with connect(database_path) as connection:
        return load_proposal(connection, proposal_id)


def load_proposal(connection: sqlite3.Connection, proposal_id: int) -> ProposalDetail | None:
    """Like :func:`get_proposal`, inside the caller's connection and transaction."""
    found = _load_proposals(connection, 1, proposal_id - 1)
    if not found or found[0]["proposal_id"] != proposal_id:
        return None
    run = connection.execute(
        "SELECT model, prompt_version FROM extraction_runs WHERE run_id = ?", (found[0]["run_id"],)
    ).fetchone()
    revisions = connection.execute(
        "SELECT * FROM proposal_revisions WHERE proposal_id = ? ORDER BY revision", (proposal_id,)
    ).fetchall()
    reviews = connection.execute(
        "SELECT * FROM reviews WHERE proposal_id = ? ORDER BY review_id", (proposal_id,)
    ).fetchall()
    return ProposalDetail.model_validate(
        found[0]
        | dict(run)
        | {
            "original_output": json.loads(found[0]["original_json"]),
            "revisions": [
                dict(row)
                | {
                    "payload": PAYLOAD.validate_json(row["payload_json"]),
                    "corrections": json.loads(row["corrections_json"]),
                }
                for row in revisions
            ],
            "reviews": [dict(row) for row in reviews],
        }
    )


def _load_proposals(
    connection: sqlite3.Connection,
    limit: int,
    after: int = 0,
    source_id: str | None = None,
    status: ProposalStatus | None = None,
) -> list[dict[str, Any]]:
    """Load proposals with their current revision, execution status and evidence."""
    condition = "" if source_id is None else " AND p.source_id = :source_id"
    condition += "" if status is None else " AND p.status = :status"
    rows = connection.execute(
        "SELECT p.*, current.payload_json, current.payload_sha256,"  # noqa: S608 (fixed text only)
        " first.payload_json AS first_payload_json, job.status AS execution_status"
        " FROM proposals AS p"
        " JOIN proposal_revisions AS current"
        "  ON current.proposal_id = p.proposal_id AND current.revision = p.current_revision"
        " JOIN proposal_revisions AS first"
        "  ON first.proposal_id = p.proposal_id AND first.revision = 1"
        " LEFT JOIN execution_jobs AS job"
        "  ON job.proposal_id = p.proposal_id AND job.status <> 'cancelled'"
        f" WHERE p.proposal_id > :after{condition} ORDER BY p.proposal_id LIMIT :limit",
        {"after": after, "source_id": source_id, "status": status, "limit": limit},
    ).fetchall()
    evidence: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for item in connection.execute(
        "SELECT e.*, s.start_seconds, s.speaker, m.channel_id, m.message_id, m.sent_at"
        " FROM proposal_evidence e JOIN segments s USING (segment_id)"
        " LEFT JOIN chat_messages m USING (segment_id)"
        " WHERE e.proposal_id IN (SELECT value FROM json_each(?))"
        " ORDER BY e.proposal_id, e.position",
        (json.dumps([row["proposal_id"] for row in rows]),),
    ):
        timestamp = item["sent_at"] or ingestion.format_offset(item["start_seconds"])
        evidence[item["proposal_id"]].append(dict(item) | {"timestamp": timestamp})
    return [
        dict(row)
        | {
            "revision": row["current_revision"],
            "payload": PAYLOAD.validate_json(row["payload_json"]),
            "human_corrected_fields": _differing_fields(
                row["first_payload_json"], row["payload_json"]
            ),
            "evidence": evidence[row["proposal_id"]],
        }
        for row in rows
    ]


def _differing_fields(first_json: str, current_json: str) -> list[str]:
    """Name the values that no longer are what was derived from the source."""
    if first_json == current_json:
        return []
    first, current = json.loads(first_json), json.loads(current_json)
    return [name for name in first if name != "open_questions" and first[name] != current[name]]


def _load_stored_candidates(
    connection: sqlite3.Connection, source_id: str, segments: Sequence[Segment]
) -> list[Candidate]:
    """Return earlier proposals in the form used for recognizing repeats.

    Repeats are compared with what the source says, so human corrections play no part here.
    """
    by_id = {segment.segment_id: segment for segment in segments}
    return [
        Candidate.stored(
            proposal["proposal_id"],
            PAYLOAD.validate_json(proposal["first_payload_json"]),
            [(e["field"], by_id[e["segment_id"]], e["quote"]) for e in proposal["evidence"]],
        )
        for proposal in _load_proposals(connection, ingestion.MAX_ROW_ID, 0, source_id)
    ]
