"""Ingestion policy tests, run against the service without HTTP."""

import hashlib
import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

from app.adapters import LocalFileSource, SourceReadError, SourceTooLargeError, StreamSource
from app.db import connect, initialize_database
from app.ingestion import (
    MAX_METADATA_BYTES,
    MAX_TRANSCRIPT_BYTES,
    IngestionStoppedError,
    ingest_meeting,
    list_attempts,
    list_segments,
    list_sources,
    parse_transcript,
    read_consented_metadata,
)
from app.schemas import IngestionOutcome, IngestionResult, MeetingMetadata


def make_metadata(**changes: Any) -> dict[str, Any]:
    """Metadata for a small meeting that has nothing to do with the sample data."""
    return {
        "source_id": "garden-club-01",
        "source_type": "meeting",
        "title": "Garden club",
        "started_at": "2026-03-02T18:00:00+00:00",
        "timezone": "Europe/London",
        "duration_seconds": 60,
        "consent": True,
        "participants": [{"name": "Ana Lima"}, {"name": "Bo Chen"}],
    } | changes


def as_source(content: object) -> StreamSource:
    raw = content if isinstance(content, bytes) else json.dumps(content).encode()
    return StreamSource(io.BytesIO(raw))


def stopped_by(content: object) -> IngestionStoppedError:
    with pytest.raises(IngestionStoppedError) as caught:
        read_consented_metadata(as_source(content))
    return caught.value


# --- Consent gate -------------------------------------------------------------


def test_boolean_true_consent_passes() -> None:
    assert read_consented_metadata(as_source(make_metadata())).source_id == "garden-club-01"


@pytest.mark.parametrize("consent", [False, None, "true", "True", "yes", 1, 1.0, [True], {}])
def test_anything_but_boolean_true_is_refused(consent: object) -> None:
    error = stopped_by(make_metadata(consent=consent))

    assert error.outcome is IngestionOutcome.REFUSED_WITHOUT_CONSENT
    assert error.source_id == "garden-club-01"


def test_missing_consent_is_refused() -> None:
    metadata = make_metadata()
    del metadata["consent"]

    assert stopped_by(metadata).outcome is IngestionOutcome.REFUSED_WITHOUT_CONSENT


def test_missing_consent_is_reported_before_any_other_problem() -> None:
    error = stopped_by({"consent": False, "title": 5, "source_id": "not a valid id!"})

    assert error.outcome is IngestionOutcome.REFUSED_WITHOUT_CONSENT
    assert error.source_id is None, "malformed text must not reach the audit trail"


def test_a_second_consent_key_cannot_override_the_first() -> None:
    text = json.dumps(make_metadata(consent=False))
    smuggled = text[:-1] + ', "consent": true}'
    assert json.loads(smuggled)["consent"] is True, "an ordinary parser would be fooled"

    assert stopped_by(smuggled.encode()).outcome is IngestionOutcome.REJECTED_INVALID_METADATA


# --- Metadata -------------------------------------------------------------------


@pytest.mark.parametrize(
    ("changes", "named"),
    [
        ({"source_id": "../../etc/passwd"}, "source_id"),
        ({"source_id": "a b"}, "source_id"),
        ({"source_type": "chat_export"}, "source_type"),
        ({"started_at": "2026-03-02T18:00:00"}, "started_at"),
        ({"started_at": "2026-03-02T18:00:00+05:30"}, "offset"),
        ({"timezone": "Mars/Olympus"}, "timezone"),
        ({"duration_seconds": "60"}, "duration_seconds"),
        ({"duration_seconds": 0}, "duration_seconds"),
        ({"participants": []}, "participants"),
        ({"participants": [{"name": "Ana Lima"}, {"name": "Ana Lima"}]}, "unique"),
        ({"participants": [{"name": "Ana: Lima"}]}, "participants.0.name"),
        ({"status": "normalized"}, "unknown fields"),
        ({"fingerprint": "abc"}, "unknown fields"),
    ],
)
def test_invalid_metadata_is_rejected_by_field(changes: dict[str, Any], named: str) -> None:
    error = stopped_by(make_metadata(**changes))

    assert error.outcome is IngestionOutcome.REJECTED_INVALID_METADATA
    assert named in error.reason


def test_metadata_errors_do_not_repeat_values_or_unknown_names() -> None:
    error = stopped_by(make_metadata(timezone="private-value", **{"private-name": 1}))

    assert "timezone" in error.reason
    assert "private" not in error.reason


@pytest.mark.parametrize("content", [b"", b"{", b"\xff\xfe", b"[]", b"null", b"[" * 60_000])
def test_unreadable_metadata_is_rejected(content: bytes) -> None:
    assert stopped_by(content).outcome is IngestionOutcome.REJECTED_INVALID_METADATA


def test_oversized_metadata_is_rejected() -> None:
    error = stopped_by(b" " * (MAX_METADATA_BYTES + 1))

    assert error.outcome is IngestionOutcome.REJECTED_TOO_LARGE


# --- File access -----------------------------------------------------------------


def test_local_file_is_opened_only_when_read_and_within_the_limit(tmp_path: Path) -> None:
    path = tmp_path / "private-name.txt"
    source = LocalFileSource(path)  # does not exist yet: creating the object opens nothing

    with pytest.raises(SourceReadError) as caught:
        source.read(10)
    assert "private-name" not in str(caught.value)

    path.write_bytes(b"0123456789")
    assert source.read(10) == b"0123456789"
    with pytest.raises(SourceTooLargeError):
        source.read(9)


# --- Normalization ------------------------------------------------------------------

GARDEN_TRANSCRIPT = "[00:00:02] Ana Lima: Shall we start?\n[00:00:05] Bo Chen: Yes: the roses.\n"


def parse(transcript: str | bytes) -> list[tuple[int, str, str]]:
    content = transcript if isinstance(transcript, bytes) else transcript.encode()
    metadata = MeetingMetadata.model_validate_json(json.dumps(make_metadata()))
    return [tuple(segment) for segment in parse_transcript(content, metadata)]


def test_segments_keep_speaker_time_and_text() -> None:
    assert parse(GARDEN_TRANSCRIPT) == [
        (2, "Ana Lima", "Shall we start?"),
        (5, "Bo Chen", "Yes: the roses."),
    ]


@pytest.mark.parametrize(
    "text",
    [
        "  two leading spaces",
        "trailing space ",
        "tab\there",
        "caf\u00e9 \U0001f44d",
        "a\u2028b",
        "a\x0bb",
    ],
)
def test_text_is_never_altered(text: str) -> None:
    assert parse(f"[00:00:02] Ana Lima: {text}\n") == [(2, "Ana Lima", text)]


def test_turns_in_the_same_second_stay_separate_and_in_order() -> None:
    transcript = "[00:00:05] Ana Lima: Yes.\n[00:00:05] Bo Chen: Yes.\n[00:00:05] Ana Lima: Good."

    assert parse(transcript) == [
        (5, "Ana Lima", "Yes."),
        (5, "Bo Chen", "Yes."),
        (5, "Ana Lima", "Good."),
    ]


def test_windows_line_endings_byte_order_mark_and_blank_lines_are_accepted() -> None:
    windows = "\ufeff" + GARDEN_TRANSCRIPT.replace("\n", "\r\n\r\n")

    assert parse(windows) == parse(GARDEN_TRANSCRIPT)


@pytest.mark.parametrize(
    ("transcript", "reason"),
    [
        ("", "empty"),
        ("\n  \n", "empty"),
        (b"[00:00:02] Ana Lima: caf\xe9", "not valid UTF-8"),
        ("[00:00:02] no speaker here", "line 1: expected"),
        ("[00:00:02] Ana Lima:", "line 1: expected"),
        ("[00:00:02] Ana Lima:   ", "line 1: expected"),
        ("Ana Lima: no time", "line 1: expected"),
        ("[00:00:02] Zoe: hello", "line 1: the speaker is missing or not a listed participant"),
        ("[00:00:02] ana lima: hello", "line 1: the speaker"),
        ("[00:60:00] Ana Lima: hello", "line 1: the timestamp is not a valid time"),
        ("[00:01:01] Ana Lima: hello", "line 1: the timestamp is after the end"),
        ("[00:00:05] Ana Lima: a\n[00:00:04] Bo Chen: b", "line 2: the timestamp is earlier"),
        ("[00:00:02] Ana Lima: hello\n[00:00:0", "line 2: expected"),
    ],
)
def test_malformed_transcripts_are_rejected_with_a_line_number(
    transcript: str | bytes, reason: str
) -> None:
    with pytest.raises(IngestionStoppedError) as caught:
        parse(transcript)

    assert caught.value.outcome is IngestionOutcome.REJECTED_AS_MALFORMED
    assert reason in caught.value.reason
    assert "hello" not in caught.value.reason


# --- Storage ------------------------------------------------------------------------


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "test.db"
    initialize_database(path)
    return path


def ingest(
    database: Path, transcript: str | bytes = GARDEN_TRANSCRIPT, **changes: Any
) -> IngestionResult:
    content = transcript if isinstance(transcript, bytes) else transcript.encode()
    return ingest_meeting(database, as_source(make_metadata(**changes)), as_source(content))


def stored_counts(database: Path) -> tuple[int, int]:
    with connect(database) as connection:
        sources = connection.execute("SELECT count(*) FROM sources").fetchone()[0]
        segments = connection.execute("SELECT count(*) FROM segments").fetchone()[0]
    return sources, segments


class ForbiddenSource:
    """Fails the test if anyone reads it."""

    def read(self, max_bytes: int) -> bytes:
        raise AssertionError("the transcript was read without consent")


def test_an_unrelated_external_meeting_is_stored_with_stable_ids(database: Path) -> None:
    result = ingest(database)

    assert (result.outcome, result.segment_count) == (IngestionOutcome.ACCEPTED, 2)
    segments = list_segments(database, "garden-club-01", limit=10).items
    assert [(s.segment_id, s.timestamp, s.speaker, s.text) for s in segments] == [
        ("garden-club-01:00001", "00:00:02", "Ana Lima", "Shall we start?"),
        ("garden-club-01:00002", "00:00:05", "Bo Chen", "Yes: the roses."),
    ]
    with connect(database) as connection:
        row = connection.execute("SELECT content_sha256, consent FROM sources").fetchone()
    assert row["content_sha256"] == hashlib.sha256(GARDEN_TRANSCRIPT.encode()).hexdigest()
    assert row["consent"] == 1


@pytest.mark.parametrize("consent", [False, None, "true", 1])
def test_service_never_reads_a_transcript_without_consent(database: Path, consent: object) -> None:
    result = ingest_meeting(
        database, as_source(make_metadata(consent=consent, title="private")), ForbiddenSource()
    )

    assert result.outcome is IngestionOutcome.REFUSED_WITHOUT_CONSENT
    assert stored_counts(database) == (0, 0)
    [attempt] = list_attempts(database, limit=10).items
    assert attempt.source_id == "garden-club-01"
    assert "private" not in attempt.model_dump_json()


def test_invalid_metadata_also_stops_before_the_transcript(database: Path) -> None:
    result = ingest_meeting(database, as_source(make_metadata(title="")), ForbiddenSource())

    assert result.outcome is IngestionOutcome.REJECTED_INVALID_METADATA


def test_a_late_error_in_a_transcript_stores_nothing(database: Path) -> None:
    result = ingest(database, GARDEN_TRANSCRIPT + "[00:00:09] Nobody: hello")

    assert result.outcome is IngestionOutcome.REJECTED_AS_MALFORMED
    assert stored_counts(database) == (0, 0)
    assert list_attempts(database, limit=10).items[0].reason == result.reason


def test_oversized_and_missing_transcripts_are_rejected(database: Path, tmp_path: Path) -> None:
    too_large = ingest(database, b"x" * (MAX_TRANSCRIPT_BYTES + 1))
    missing = ingest_meeting(
        database, as_source(make_metadata()), LocalFileSource(tmp_path / "missing.txt")
    )

    assert too_large.outcome is IngestionOutcome.REJECTED_TOO_LARGE
    assert missing.outcome is IngestionOutcome.REJECTED_AS_MALFORMED
    assert str(tmp_path) not in missing.reason


def test_identical_ingestion_changes_nothing_but_is_recorded(database: Path) -> None:
    ingest(database)
    result = ingest(database)

    assert result.outcome is IngestionOutcome.DUPLICATE
    assert stored_counts(database) == (1, 2)
    outcomes = [attempt.outcome for attempt in list_attempts(database, limit=10).items]
    assert outcomes == [IngestionOutcome.DUPLICATE, IngestionOutcome.ACCEPTED]


@pytest.mark.parametrize(
    ("transcript", "changes", "reason"),
    [
        (GARDEN_TRANSCRIPT.replace("roses", "tulips"), {}, "already stored with different"),
        (GARDEN_TRANSCRIPT, {"title": "Another title"}, "already stored with different"),
        (GARDEN_TRANSCRIPT, {"source_id": "other-id"}, "already stored as garden-club-01"),
    ],
)
def test_conflicts_never_overwrite_the_stored_evidence(
    database: Path, transcript: str, changes: dict[str, Any], reason: str
) -> None:
    ingest(database)
    before = list_segments(database, "garden-club-01", limit=10)

    result = ingest(database, transcript, **changes)

    assert result.outcome is IngestionOutcome.REJECTED_CONFLICT
    assert reason in result.reason
    assert list_segments(database, "garden-club-01", limit=10) == before
    assert list_sources(database, limit=10).items[0].title == "Garden club"


def test_a_database_error_midway_rolls_everything_back(database: Path) -> None:
    with connect(database) as connection:
        connection.execute(
            "CREATE TRIGGER fail_on_second BEFORE INSERT ON segments WHEN NEW.ordinal = 2"
            " BEGIN SELECT RAISE(ABORT, 'disk problem'); END"
        )

    with pytest.raises(sqlite3.IntegrityError, match="disk problem"):
        ingest(database)

    assert stored_counts(database) == (0, 0)
    assert list_attempts(database, limit=10).items == []
    with connect(database) as connection:
        connection.execute("DROP TRIGGER fail_on_second")
    assert ingest(database).outcome is IngestionOutcome.ACCEPTED


def test_simultaneous_identical_uploads_store_one_source(database: Path) -> None:
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes = list(pool.map(lambda _: ingest(database).outcome, range(8)))

    assert outcomes.count(IngestionOutcome.ACCEPTED) == 1
    assert outcomes.count(IngestionOutcome.DUPLICATE) == 7
    assert stored_counts(database) == (1, 2)


def test_listings_are_paginated_without_gaps_or_repeats(database: Path) -> None:
    for number in range(5):
        ingest(database, f"[00:00:0{number}] Ana Lima: Hi", source_id=f"meeting-{number}")

    first = list_sources(database, limit=2)
    second = list_sources(database, limit=2, after=first.next_cursor)
    third = list_sources(database, limit=2, after=second.next_cursor)
    seen = [item.source_id for page in (first, second, third) for item in page.items]
    assert seen == [f"meeting-{number}" for number in range(5)]
    assert third.next_cursor is None

    newest = list_attempts(database, limit=3)
    rest = list_attempts(database, limit=3, before=newest.next_cursor)
    assert [a.attempt_id for a in (*newest.items, *rest.items)] == [5, 4, 3, 2, 1]
    assert list_segments(database, "not-stored", limit=2) is None
