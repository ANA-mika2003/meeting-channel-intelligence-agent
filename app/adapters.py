"""Interfaces to external systems, their implementations and the factories that choose between them.

Business code depends on the :class:`LLMClient` protocol, never on a provider. Model output is only
ever returned as validated data: the interface has no way to pass tools to the model. Source
files are read through :class:`FileSource`, so policy code never deals with paths or uploads.
"""

import asyncio
import itertools
import sqlite3
import time
from collections.abc import Sequence
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from pathlib import Path
from typing import Any, BinaryIO, NamedTuple, Protocol

from google import genai
from google.genai import types

# The SDK exposes no public names for the errors its Interactions API raises. The offline adapter
# tests run the real SDK, so an upgrade that moves these classes fails there first.
from google.genai._interactions import APIConnectionError, APIError, APIStatusError
from pydantic import BaseModel, ValidationError

from app.config import Settings
from app.schemas import NewTrackerItem, TrackerItem

MAX_RETRY_WAIT_SECONDS = 30.0
RETRYABLE_STATUS_CODES = frozenset({408, 429, 500, 502, 503, 504})


class LLMError(Exception):
    """Base class for every failure of a model call."""


class LLMProviderError(LLMError):
    """The provider could not be reached or refused the request."""


class LLMResponseError(LLMError):
    """The provider answered, but not with complete JSON matching the schema.

    ``raw_output`` holds the untrusted text so that a caller can build a corrective retry. It is
    kept out of the message because messages are logged and may otherwise leak source content.
    """

    def __init__(self, message: str, raw_output: str) -> None:
        super().__init__(message)
        self.raw_output = raw_output


class LLMClient(Protocol):
    """What the application needs from any language model."""

    def generate_structured[ResponseT: BaseModel](
        self, prompt: str, response_schema: type[ResponseT]
    ) -> ResponseT:
        """Return the model's answer to ``prompt`` as a validated ``response_schema`` instance.

        Raises:
            LLMProviderError: the provider call failed.
            LLMResponseError: the answer was incomplete or did not match the schema.
        """
        ...


def parse_structured_response[ResponseT: BaseModel](
    raw_output: str, response_schema: type[ResponseT]
) -> ResponseT:
    """Validate raw model text against a schema, in time linear in the length of the text.

    Strict mode rejects near-misses such as the string ``"true"`` for a boolean instead of quietly
    converting them.
    """
    try:
        return response_schema.model_validate_json(raw_output, strict=True)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(map(str, item['loc'])) or 'response'}: {item['type']}"
            for item in error.errors(include_input=False, include_url=False, include_context=False)
        )
        # `from None`: Pydantic's own message would quote the rejected content.
        raise LLMResponseError(
            f"Model response does not match {response_schema.__name__} ({problems})", raw_output
        ) from None


def _retry_after_seconds(error: APIError) -> float | None:
    """Return the wait requested by a ``Retry-After`` header, or None if absent or unreadable.

    HTTP allows either a number of seconds or a date.
    """
    if not isinstance(error, APIStatusError):
        return None
    value = error.response.headers.get("retry-after", "").strip()
    if value.isdecimal():
        return float(value)
    try:
        return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
    except ValueError:
        return None


class GeminiClient:
    """:class:`LLMClient` backed by the Gemini Interactions API.

    One call makes at most ``max_retries + 1`` attempts and never outlasts ``deadline_seconds``,
    which covers attempts and waits together. ``timeout_seconds`` limits how long a single attempt
    may go without hearing from the server. Only temporary failures are retried: connection errors,
    timeouts and the statuses in ``RETRYABLE_STATUS_CODES``. Repeating a call is safe because it is
    stateless. Correcting a badly formed answer is the caller's decision, because only the caller
    knows what to change.
    """

    def __init__(
        self,
        api_key: str,
        model: str,
        timeout_seconds: float,
        deadline_seconds: float,
        max_retries: int,
        thinking_level: str,
    ) -> None:
        self._thinking_level = thinking_level
        self._api_key = api_key
        self._model = model
        self._deadline_seconds = deadline_seconds
        self._max_retries = max_retries
        self._http_options = types.HttpOptions(
            timeout=int(timeout_seconds * 1000),  # the SDK expects milliseconds
            # One attempt means no SDK retries: this class owns the only retry loop.
            retry_options=types.HttpRetryOptions(attempts=1),
        )

    def generate_structured[ResponseT: BaseModel](
        self, prompt: str, response_schema: type[ResponseT]
    ) -> ResponseT:
        """See :meth:`LLMClient.generate_structured`.

        Call this from ordinary code or a worker thread, not from inside a running event loop.
        """
        interaction = asyncio.run(
            self._create_interaction(
                model=self._model,
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": response_schema.model_json_schema(),
                },
                generation_config={"thinking_level": self._thinking_level},
                store=False,  # the API otherwise keeps prompts and answers on Google's servers
                automatic_continuation=False,  # one call must not become several hidden requests
            )
        )

        raw_output = interaction.output_text or ""
        if interaction.status != "completed":
            raise LLMResponseError(
                f"Gemini stopped with status {interaction.status!r} before finishing", raw_output
            )
        return parse_structured_response(raw_output, response_schema)

    async def _create_interaction(self, **request: Any) -> Any:
        """Send the request, retrying temporary failures until the overall deadline.

        This is asynchronous only so that the deadline can cancel an attempt in progress. HTTP
        timeouts cannot do that: they restart with every byte, so a slow trickle never trips them.
        """
        clock = asyncio.get_running_loop().time
        deadline = clock() + self._deadline_seconds
        last_failure = "no answer received"
        client = genai.Client(api_key=self._api_key, http_options=self._http_options)
        try:
            async with asyncio.timeout_at(deadline), client.aio as gemini:
                for retries_used in itertools.count():
                    try:
                        return await gemini.interactions.create(**request)
                    except APIError as error:
                        last_failure = self._describe(error)
                        wait = self._retry_wait(error, retries_used, deadline - clock())
                    await asyncio.sleep(wait)
        except TimeoutError:
            raise LLMProviderError(
                f"Gemini request for model {self._model} passed its overall deadline of "
                f"{self._deadline_seconds:g} s; last failure: {last_failure}"
            ) from None

    def _retry_wait(self, error: APIError, retries_used: int, remaining: float) -> float:
        """Return how long to wait before the next attempt.

        A ``Retry-After`` header is respected exactly or not at all: retrying earlier than asked
        would only be refused again.

        Raises:
            LLMProviderError: another attempt is pointless or not allowed.
        """
        failure = f"Gemini request failed for model {self._model} {self._describe(error)}"
        temporary = (
            isinstance(error, APIConnectionError) or error.status_code in RETRYABLE_STATUS_CODES
        )
        if not temporary or retries_used >= self._max_retries:
            raise LLMProviderError(f"{failure} [attempts: {retries_used + 1}]") from None

        wait = _retry_after_seconds(error)
        if wait is None:
            wait = min(2.0**retries_used, MAX_RETRY_WAIT_SECONDS)
        elif wait > MAX_RETRY_WAIT_SECONDS:
            raise LLMProviderError(
                f"{failure} [the provider asked to wait {wait:.0f} s, more than the "
                f"{MAX_RETRY_WAIT_SECONDS:.0f} s limit; try again later]"
            ) from None
        if wait >= remaining:
            raise LLMProviderError(
                f"{failure} [the next attempt needs a {wait:.0f} s wait, but only "
                f"{max(remaining, 0):.1f} s of the overall deadline remain]"
            ) from None
        return wait

    def _describe(self, error: APIError) -> str:
        """Summarize an SDK error without the API key.

        Callers raise ``from None``, because the SDK error itself carries the request and its key.
        """
        status = f"HTTP {error.status_code}" if error.status_code else type(error).__name__
        return f"({status}): {str(error).replace(self._api_key, '[redacted]')}"


def create_llm_client(settings: Settings) -> LLMClient:
    """Build the configured provider client.

    This is the only place that names a provider. Adding one means a new class, a new
    ``LLM_PROVIDER`` value and a new branch here.

    Raises:
        ConfigurationError: the provider's credentials are missing.
    """
    return GeminiClient(
        api_key=settings.require_gemini_api_key(),
        model=settings.gemini_model,
        timeout_seconds=settings.llm_timeout_seconds,
        deadline_seconds=settings.llm_deadline_seconds,
        max_retries=settings.llm_max_retries,
        thinking_level=settings.gemini_thinking_level,
    )


class SourceReadError(Exception):
    """A source file could not be read. The message contains neither its path nor its content."""


class SourceTooLargeError(SourceReadError):
    """A source file is larger than the caller allows."""


class FileSource(Protocol):
    """One readable file. Holding a FileSource does not open it; only :meth:`read` does."""

    def read(self, max_bytes: int) -> bytes:
        """Return the whole content.

        Raises:
            SourceTooLargeError: there are more than ``max_bytes`` bytes.
            SourceReadError: the content could not be read.
        """
        ...


def _read_bounded(stream: BinaryIO, max_bytes: int) -> bytes:
    """Read at most one byte beyond the limit, so an oversized file never fills memory."""
    content = stream.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise SourceTooLargeError(f"the file is larger than {max_bytes} bytes")
    return content


class LocalFileSource:
    """:class:`FileSource` for a file on this machine. Only trusted code may choose the path."""

    def __init__(self, path: Path) -> None:
        self._path = path

    def read(self, max_bytes: int) -> bytes:
        try:
            with self._path.open("rb") as stream:
                return _read_bounded(stream, max_bytes)
        except OSError:
            raise SourceReadError("the file is missing or cannot be read") from None


class StreamSource:
    """:class:`FileSource` for an already open stream, such as an upload. The owner closes it."""

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream

    def read(self, max_bytes: int) -> bytes:
        return _read_bounded(self._stream, max_bytes)


class TrackerError(Exception):
    """The tracker did not accept or answer a request. The message is safe to log and store."""


class TrackerWrite(NamedTuple):
    item: TrackerItem
    created: bool  # False if an item with this idempotency key existed already


class Tracker(Protocol):
    """What the application needs from a work tracker.

    Only ``app/tracker.py`` may call :meth:`create_item`, after it has checked the approval.
    """

    def create_item(self, item: NewTrackerItem, idempotency_key: str) -> TrackerWrite:
        """Create an item, or return the one created earlier with the same key.

        Raises:
            TrackerError: nothing is known to have been written; repeating with the key is safe.
        """
        ...

    def list_items(self, limit: int, after: str | None = None) -> list[TrackerItem]:
        """Return items in the tracker's own order, starting behind the item ID ``after``."""
        ...


class MockTracker:
    """:class:`Tracker` over a table in the local database.

    It works inside the caller's transaction. The item and the record that the job succeeded are
    therefore written together or not at all.
    """

    def __init__(self, connection: sqlite3.Connection) -> None:
        self._connection = connection

    def create_item(self, item: NewTrackerItem, idempotency_key: str) -> TrackerWrite:
        try:
            cursor = self._connection.execute(
                "INSERT INTO mock_tracker_items (idempotency_key, title, description, assignee,"
                " due_date, status, created_at) VALUES (?, ?, ?, ?, ?, 'open', ?)"
                " ON CONFLICT (idempotency_key) DO NOTHING",
                (
                    idempotency_key,
                    item.title,
                    item.description,
                    item.assignee,
                    item.due_date,
                    datetime.now(UTC).isoformat(timespec="seconds"),
                ),
            )
            row = self._connection.execute(
                "SELECT * FROM mock_tracker_items WHERE idempotency_key = ?", (idempotency_key,)
            ).fetchone()
        except sqlite3.Error as error:
            raise TrackerError(f"the mock tracker failed: {type(error).__name__}") from error
        return TrackerWrite(self._to_item(row), created=cursor.rowcount == 1)

    def seed(self, items: Sequence[dict[str, str | None]]) -> int:
        """Add sample items that seem to come from other people. Returns how many were new."""
        return self._connection.executemany(
            "INSERT INTO mock_tracker_items (idempotency_key, title, description, assignee,"
            " due_date, status, created_at) VALUES (:key, :title, :description, :assignee,"
            " :due_date, :status, :created_at) ON CONFLICT (idempotency_key) DO NOTHING",
            [item | {"key": f"sample:{number}"} for number, item in enumerate(items, start=1)],
        ).rowcount

    def list_items(self, limit: int, after: str | None = None) -> list[TrackerItem]:
        number = (after or "").removeprefix("MOCK-")
        rows = self._connection.execute(
            "SELECT * FROM mock_tracker_items WHERE item_number > ? ORDER BY item_number LIMIT ?",
            (int(number) if number.isdecimal() else 0, limit),
        )
        return [self._to_item(row) for row in rows]

    @staticmethod
    def _to_item(row: sqlite3.Row) -> TrackerItem:
        return TrackerItem.model_validate(dict(row) | {"item_id": f"MOCK-{row['item_number']}"})


def create_tracker(settings: Settings, connection: sqlite3.Connection) -> Tracker:
    """Build the configured tracker client.

    This is the only place that names a tracker. A real one means a new class, a new
    ``TRACKER_PROVIDER`` value and a branch here; it would ignore ``connection``.
    """
    return MockTracker(connection)
