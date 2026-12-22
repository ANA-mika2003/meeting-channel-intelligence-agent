"""Meeting ingestion policy. It knows nothing about HTTP, file paths or uploads."""

import json
from typing import Any

from pydantic import TypeAdapter, ValidationError

from app.adapters import FileSource, SourceReadError, SourceTooLargeError
from app.schemas import Identifier, IngestionOutcome, MeetingMetadata

MAX_METADATA_BYTES = 64 * 1024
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
    invalid = IngestionOutcome.REJECTED_INVALID_METADATA
    try:
        text = metadata.read(MAX_METADATA_BYTES).decode("utf-8-sig")
        raw = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except SourceTooLargeError as error:
        reason = f"metadata: {error}"
        raise IngestionStoppedError(IngestionOutcome.REJECTED_TOO_LARGE, reason) from None
    except SourceReadError as error:
        raise IngestionStoppedError(invalid, f"metadata: {error}") from None
    except (ValueError, RecursionError):
        raise IngestionStoppedError(
            invalid, "metadata: not a valid UTF-8 JSON document with unique keys"
        ) from None
    if not isinstance(raw, dict):
        raise IngestionStoppedError(invalid, "metadata: must be a JSON object")

    source_id = _safe_source_id(raw.get("source_id"))
    # `is not True` also refuses 1 and "true", which would count as true in a normal comparison.
    if raw.get("consent") is not True:
        raise IngestionStoppedError(
            IngestionOutcome.REFUSED_WITHOUT_CONSENT,
            "consent is not the boolean true, so the transcript was not opened",
            source_id,
        )
    try:
        # Validating the JSON text, not the dictionary, lets strict mode accept ISO dates.
        return MeetingMetadata.model_validate_json(text)
    except ValidationError as error:
        problems = "; ".join(_describe_problem(item) for item in error.errors(include_url=False))
        raise IngestionStoppedError(invalid, f"metadata: {problems}", source_id) from None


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
