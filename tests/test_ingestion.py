"""Ingestion policy tests, run against the service without HTTP."""

import io
import json
from pathlib import Path
from typing import Any

import pytest

from app.adapters import LocalFileSource, SourceReadError, SourceTooLargeError, StreamSource
from app.ingestion import MAX_METADATA_BYTES, IngestionStoppedError, read_consented_metadata
from app.schemas import IngestionOutcome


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
