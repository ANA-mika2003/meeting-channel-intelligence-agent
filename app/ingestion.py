"""Meeting ingestion: consent, validation, normalization and storage.

Meetings enter source storage only here, and chat exports only through ``app/chat.py``, which uses
the same consent check. It knows nothing about HTTP, file paths or uploads, so the
API, the seed script and the tests all go through the same checks.
"""

import hashlib
import json
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, NamedTuple

from pydantic import BaseModel, TypeAdapter, ValidationError

from app.adapters import FileSource, SourceReadError, SourceTooLargeError
from app.db import connect, index_source, transaction
from app.schemas import (
    Identifier,
    IngestionAttempt,
    IngestionOutcome,
    IngestionResult,
    MeetingMetadata,
    Page,
    Segment,
    SourceSummary,
)

MAX_METADATA_BYTES = 64 * 1024
MAX_TRANSCRIPT_BYTES = 2 * 1024 * 1024  # a 25-minute meeting needs about 12 KB
MAX_ROW_ID = 2**63 - 1  # SQLite's largest integer key
SEGMENT_LINE = re.compile(r"\[([0-9]{2}):([0-9]{2}):([0-9]{2})\] ([^:]+): (.+)")
IDENTIFIER: TypeAdapter[str] = TypeAdapter(Identifier)


class IngestionStoppedError(Exception):
    """A source may not be stored. The message is safe to log, store and return to a client."""

    def __init__(
        self, outcome: IngestionOutcome, reason: str, source_id: str | None = None
    ) -> None:
        super().__init__(reason)
        self.outcome = outcome
        self.reason = reason
        self.source_id = source_id


def _reject_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """JSON parsers keep the last duplicate, so a second ``consent`` could override the first."""
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate key")
    return result


def read_consented_metadata(metadata: FileSource) -> MeetingMetadata:
    """Read and validate metadata. Returning at all means that consent was given.

    This is the consent gate. Callers must get a result from here before they touch the
    transcript. Consent is judged before the other fields, so that a source without consent is
    always reported as refused and nothing else about it is examined.

    Raises:
        IngestionStoppedError: consent is not the boolean ``true``, or the metadata is invalid.
    """
    raw, source_id = read_consented_json(
        metadata, MAX_METADATA_BYTES, "metadata", "so the transcript was not opened"
    )
    return validate(MeetingMetadata, raw, "metadata", source_id)


def read_consented_json(
    document: FileSource, limit: int, name: str, consequence: str
) -> tuple[dict[str, Any], str | None]:
    """Read a JSON object and check its consent. Returns the object and its ID, if well formed.

    Raises:
        IngestionStoppedError: consent is not the boolean ``true``, or this is not a JSON object.
    """
    invalid = IngestionOutcome.REJECTED_INVALID_METADATA
    try:
        text = document.read(limit).decode("utf-8-sig")
        raw = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except SourceTooLargeError as error:
        reason = f"{name}: {error}"
        raise IngestionStoppedError(IngestionOutcome.REJECTED_TOO_LARGE, reason) from None
    except SourceReadError as error:
        raise IngestionStoppedError(invalid, f"{name}: {error}") from None
    except (ValueError, RecursionError):
        raise IngestionStoppedError(
            invalid, f"{name}: not a valid UTF-8 JSON document with unique keys"
        ) from None
    if not isinstance(raw, dict):
        raise IngestionStoppedError(invalid, f"{name}: must be a JSON object")

    source_id = _safe_source_id(raw.get("source_id"))
    # `is not True` also refuses 1 and "true", which would count as true in a normal comparison.
    if raw.get("consent") is not True:
        raise IngestionStoppedError(
            IngestionOutcome.REFUSED_WITHOUT_CONSENT,
            f"consent is not the boolean true, {consequence}",
            source_id,
        )
    return raw, source_id


def validate[ModelT: BaseModel](
    model: type[ModelT], raw: object, name: str, source_id: str | None
) -> ModelT:
    """Validate parsed JSON strictly, and report problems without repeating any value."""
    try:
        # Validating JSON text, not Python objects, lets strict mode accept ISO dates.
        return model.model_validate_json(json.dumps(raw))
    except ValidationError as error:
        problems = "; ".join(_describe_problem(item) for item in error.errors(include_url=False))
        raise IngestionStoppedError(
            IngestionOutcome.REJECTED_INVALID_METADATA, f"{name}: {problems}", source_id
        ) from None


def _safe_source_id(value: object) -> str | None:
    """Return the ID only if it is well formed, so the audit trail never stores arbitrary text."""
    try:
        return IDENTIFIER.validate_python(value, strict=True)
    except ValidationError:
        return None


def _describe_problem(item: Any) -> str:
    """Name the field and the rule, never the rejected value or an unknown field's name."""
    if item["type"] == "extra_forbidden":
        return "unknown fields are not allowed"
    location = ".".join(map(str, item["loc"])) or "document"
    return f"{location}: {item['msg']}"


class ParsedSegment(NamedTuple):
    start_seconds: int
    speaker: str
    text: str


def parse_transcript(content: bytes, metadata: MeetingMetadata) -> list[ParsedSegment]:
    """Turn ``[HH:MM:SS] Speaker: text`` lines into segments, in one pass.

    Nothing is repaired: the first problem rejects the whole transcript, because guessing a
    missing speaker or time would invent evidence. The text is kept exactly as written. Only line
    endings, a leading byte-order mark and blank lines are ignored.

    Takes O(n) time and memory for n bytes of input; speaker lookups use a set.

    Raises:
        IngestionStoppedError: the content breaks the format. The message gives a line number only.
    """
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError:
        raise _malformed("the transcript is not valid UTF-8") from None

    speakers = {participant.name for participant in metadata.participants}
    segments: list[ParsedSegment] = []
    previous_start = -1
    # Not splitlines(): that also splits on characters that can legitimately occur inside text.
    for number, raw_line in enumerate(text.split("\n"), start=1):
        line = raw_line.removesuffix("\r")
        if not line.strip():
            continue
        match = SEGMENT_LINE.fullmatch(line)
        if match is None or not match[5].strip():
            raise _malformed(f"line {number}: expected '[HH:MM:SS] Speaker: text'")
        hours, minutes, seconds = int(match[1]), int(match[2]), int(match[3])
        if minutes > 59 or seconds > 59:
            raise _malformed(f"line {number}: the timestamp is not a valid time")
        start = hours * 3600 + minutes * 60 + seconds
        # Two turns may start in the same second: line order, not time, identifies a segment.
        if start < previous_start:
            raise _malformed(f"line {number}: the timestamp is earlier than the previous one")
        if start > metadata.duration_seconds:
            raise _malformed(f"line {number}: the timestamp is after the end of the meeting")
        if match[4] not in speakers:
            raise _malformed(f"line {number}: the speaker is missing or not a listed participant")
        segments.append(ParsedSegment(start, match[4], match[5]))
        previous_start = start
    if not segments:
        raise _malformed("the transcript is empty")
    return segments


def _malformed(reason: str) -> IngestionStoppedError:
    return IngestionStoppedError(IngestionOutcome.REJECTED_AS_MALFORMED, reason)


def ingest_meeting(
    database_path: Path, metadata: FileSource, transcript: FileSource
) -> IngestionResult:
    """Ingest one meeting and record the outcome, whatever it is.

    The order matters: consent is settled before ``transcript`` is read, and the whole transcript
    is validated before anything is stored.
    """
    source_id = None
    try:
        details = read_consented_metadata(metadata)
        source_id = details.source_id
        content = _read_transcript(transcript)
        segments = parse_transcript(content, details)
    except IngestionStoppedError as stopped:
        with connect(database_path) as connection, transaction(connection):
            return record_attempt(
                connection, stopped.source_id or source_id, stopped.outcome, stopped.reason
            )
    return _store(database_path, details, content, segments)


def _read_transcript(transcript: FileSource) -> bytes:
    try:
        return transcript.read(MAX_TRANSCRIPT_BYTES)
    except SourceTooLargeError as error:
        raise IngestionStoppedError(
            IngestionOutcome.REJECTED_TOO_LARGE, f"transcript: {error}"
        ) from None
    except SourceReadError as error:
        raise _malformed(f"transcript: {error}") from None


def _store(
    database_path: Path, details: MeetingMetadata, content: bytes, segments: list[ParsedSegment]
) -> IngestionResult:
    """Store the source, its segments and the audit row together, or none of them.

    The fingerprint covers metadata and content, so a repeat counts as identical only if nothing at
    all changed. Checking and inserting share one write transaction, so two simultaneous uploads
    cannot both pass the check.
    """
    canonical = json.dumps(details.model_dump(mode="json"), sort_keys=True).encode()
    content_sha256 = hashlib.sha256(content).hexdigest()
    fingerprint = hashlib.sha256(canonical + b"\n" + content).hexdigest()

    with connect(database_path) as connection, transaction(connection):
        if existing := find_existing(connection, details.source_id, content_sha256, fingerprint):
            outcome, reason = existing
            count = len(segments) if outcome is IngestionOutcome.DUPLICATE else None
            return record_attempt(connection, details.source_id, outcome, reason, count)

        participants = [participant.model_dump() for participant in details.participants]
        connection.execute(
            "INSERT INTO sources (source_id, source_type, title, started_at, timezone,"
            " duration_seconds, channel_id, participants_json, consent, content_sha256,"
            " fingerprint, segment_count, ingested_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                details.source_id,
                details.source_type,
                details.title,
                details.started_at.isoformat(),
                details.timezone,
                details.duration_seconds,
                details.channel_id,
                json.dumps(participants, ensure_ascii=False),
                details.consent,
                content_sha256,
                fingerprint,
                len(segments),
                utc_now(),
            ),
        )
        connection.executemany(
            "INSERT INTO segments (segment_id, source_id, ordinal, start_seconds, speaker, text)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                (f"{details.source_id}:{ordinal:05}", details.source_id, ordinal, *segment)
                for ordinal, segment in enumerate(segments, start=1)
            ),
        )
        index_source(connection, details.source_id)
        return record_attempt(
            connection,
            details.source_id,
            IngestionOutcome.ACCEPTED,
            "stored",
            len(segments),
        )


def find_existing(
    connection: sqlite3.Connection, source_id: str, content_sha256: str, fingerprint: str
) -> tuple[IngestionOutcome, str] | None:
    """Say why a source must not be stored again, or return None if it is new.

    Both columns are unique, so this uses two index lookups and finds at most two rows.
    """
    existing = {
        row["source_id"]: row["fingerprint"]
        for row in connection.execute(
            "SELECT source_id, fingerprint FROM sources WHERE source_id = ? OR content_sha256 = ?",
            (source_id, content_sha256),
        )
    }
    if existing.get(source_id) == fingerprint:
        return IngestionOutcome.DUPLICATE, "identical source already stored; nothing changed"
    if source_id in existing:
        reason = "this source ID is already stored with different content or metadata"
        return IngestionOutcome.REJECTED_CONFLICT, reason
    if existing:
        reason = f"the same content is already stored as {next(iter(existing))}"
        return IngestionOutcome.REJECTED_CONFLICT, reason
    return None


def record_attempt(
    connection: sqlite3.Connection,
    source_id: str | None,
    outcome: IngestionOutcome,
    reason: str,
    segment_count: int | None = None,
) -> IngestionResult:
    """Append to the audit trail inside the caller's transaction."""
    cursor = connection.execute(
        "INSERT INTO ingestion_attempts (attempted_at, source_id, outcome, reason)"
        " VALUES (?, ?, ?, ?)",
        (utc_now(), source_id, outcome.value, reason),
    )
    return IngestionResult(
        attempt_id=cursor.lastrowid,
        source_id=source_id,
        outcome=outcome,
        reason=reason,
        segment_count=segment_count,
    )


def utc_now() -> str:
    """Return the current time as stored in the database."""
    return datetime.now(UTC).isoformat(timespec="seconds")


# --- Listings. Each fetches one row more than asked, to learn whether another page exists. Cursors
# --- are indexed keys, so a late page costs the same as the first: O(log n + limit).


def list_sources(database_path: Path, limit: int, after: str = "") -> Page[SourceSummary]:
    """Return stored sources in order of their ID."""
    with connect(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM sources WHERE source_id > ? ORDER BY source_id LIMIT ?",
            (after, limit + 1),
        ).fetchall()
    items = [SourceSummary.model_validate(dict(row)) for row in rows[:limit]]
    return Page(items=items, next_cursor=items[-1].source_id if len(rows) > limit else None)


def list_segments(
    database_path: Path, source_id: str, limit: int, after: int = 0
) -> Page[Segment] | None:
    """Return a source's segments in order, or None if the source is not stored."""
    with connect(database_path) as connection:
        rows = connection.execute(
            "SELECT s.*, m.message_id FROM segments AS s LEFT JOIN chat_messages AS m"
            " USING (segment_id) WHERE s.source_id = ? AND s.ordinal > ?"
            " ORDER BY s.ordinal LIMIT ?",
            (source_id, after, limit + 1),
        ).fetchall()
        if (
            not rows
            and not connection.execute(
                "SELECT 1 FROM sources WHERE source_id = ?", (source_id,)
            ).fetchone()
        ):
            return None
    items = [
        Segment.model_validate(dict(row) | {"timestamp": format_offset(row["start_seconds"])})
        for row in rows[:limit]
    ]
    return Page(items=items, next_cursor=items[-1].ordinal if len(rows) > limit else None)


def list_attempts(
    database_path: Path, limit: int, before: int = MAX_ROW_ID
) -> Page[IngestionAttempt]:
    """Return the audit trail, newest first."""
    with connect(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM ingestion_attempts WHERE attempt_id < ?"
            " ORDER BY attempt_id DESC LIMIT ?",
            (before, limit + 1),
        ).fetchall()
    items = [IngestionAttempt.model_validate(dict(row)) for row in rows[:limit]]
    return Page(items=items, next_cursor=items[-1].attempt_id if len(rows) > limit else None)


def format_offset(seconds: int) -> str:
    """Return an offset from the start of a meeting as HH:MM:SS."""
    return f"{seconds // 3600:02}:{seconds // 60 % 60:02}:{seconds % 60:02}"
