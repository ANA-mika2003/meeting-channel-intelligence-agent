"""Adapter contract tests. The Gemini tests run the real SDK against a fake HTTP transport."""

import asyncio
import json
import traceback
from collections.abc import Callable

import httpx2
import pytest
from pydantic import BaseModel, Field

from app.adapters import (
    GeminiClient,
    LLMClient,
    LLMProviderError,
    LLMResponseError,
    create_llm_client,
    parse_structured_response,
)
from app.config import ConfigurationError, load_settings
from tests.fakes import FakeLLMClient

FAKE_KEY = "fake-key-for-tests-only"
VALID_JSON = '{"summary": "A short note", "success": true}'


class Note(BaseModel):
    summary: str = Field(min_length=1)
    success: bool


# --- Validation shared by every client ---------------------------------------


def test_valid_response_becomes_a_schema_instance() -> None:
    assert parse_structured_response(VALID_JSON, Note) == Note(summary="A short note", success=True)


@pytest.mark.parametrize(
    "raw_output",
    [
        "",
        "Sure! Here is the JSON you asked for.",
        f"```json\n{VALID_JSON}\n```",
        '{"summary": "cut off mid-sent',
        '{"summary": "missing field"}',
        '{"summary": "wrong type", "success": "true"}',
        '{"summary": "", "success": true}',
    ],
)
def test_invalid_response_is_rejected_and_kept_for_a_corrective_retry(raw_output: str) -> None:
    with pytest.raises(LLMResponseError, match="does not match Note") as caught:
        parse_structured_response(raw_output, Note)

    assert caught.value.raw_output == raw_output


def test_rejection_message_does_not_repeat_model_content() -> None:
    raw_output = '{"summary": "private words", "success": "private too"}'

    with pytest.raises(LLMResponseError) as caught:
        parse_structured_response(raw_output, Note)

    assert "success" in str(caught.value)
    assert "private" not in "".join(traceback.format_exception(caught.value))


# --- Test double --------------------------------------------------------------


def test_fake_client_follows_the_same_contract() -> None:
    fake = FakeLLMClient(VALID_JSON, "not json")
    client: LLMClient = fake

    assert client.generate_structured("first", Note).success is True
    with pytest.raises(LLMResponseError):
        client.generate_structured("second", Note)
    assert fake.prompts == ["first", "second"]


# --- Gemini client ------------------------------------------------------------

Handler = Callable[[httpx2.Request], httpx2.Response]


def completed(text: str, status: str = "completed") -> httpx2.Response:
    """Build a provider answer in the Interactions API's response shape."""
    return httpx2.Response(
        200,
        json={
            "id": "",
            "object": "interaction",
            "created": "2026-01-01T00:00:00Z",
            "updated": "2026-01-01T00:00:00Z",
            "status": status,
            "steps": [{"type": "model_output", "content": [{"type": "text", "text": text}]}],
        },
    )


@pytest.fixture
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[..., list[httpx2.Request]]:
    """Answer the SDK's HTTP requests from a list of handlers, repeating the last; record them."""

    def install(*handlers: Handler) -> list[httpx2.Request]:
        requests: list[httpx2.Request] = []

        async def handle(_: httpx2.AsyncHTTPTransport, request: httpx2.Request) -> httpx2.Response:
            handler = handlers[min(len(requests), len(handlers) - 1)]
            requests.append(request)
            response = handler(request)
            response.request = request
            return response

        monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", handle)
        return requests

    return install


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    """Record every wait between attempts instead of sleeping."""
    recorded: list[float] = []

    async def record(seconds: float) -> None:
        recorded.append(seconds)

    monkeypatch.setattr("asyncio.sleep", record)
    return recorded


def failing(status_code: int, retry_after: str | None = None) -> Handler:
    """A provider that refuses the request."""
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    body = {"error": {"message": "provider detail"}}
    return lambda _: httpx2.Response(status_code, json=body, headers=headers)


def answering(text: str) -> Handler:
    return lambda _: completed(text)


def gemini(max_retries: int = 0, deadline_seconds: float = 100) -> GeminiClient:
    return GeminiClient(
        FAKE_KEY,
        "test-model",
        timeout_seconds=7,
        deadline_seconds=deadline_seconds,
        max_retries=max_retries,
        thinking_level="low",
    )


def test_gemini_sends_one_stateless_schema_constrained_request_without_tools(serve) -> None:
    requests = serve(lambda _: completed(VALID_JSON))

    result = gemini().generate_structured("Summarize this.", Note)

    assert result == Note(summary="A short note", success=True)
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    assert body["model"] == "test-model"
    assert "Summarize this." in json.dumps(body["input"])
    assert body["response_format"]["mime_type"] == "application/json"
    assert body["response_format"]["schema"] == Note.model_json_schema()
    assert body["store"] is False
    assert body["generation_config"] == {"thinking_level": "low"}
    assert "tools" not in body
    assert requests[0].extensions["timeout"]["read"] == 7


def test_gemini_rejects_an_answer_that_breaks_the_schema(serve) -> None:
    serve(lambda _: completed('{"summary": "no success field"}'))

    with pytest.raises(LLMResponseError, match="success: missing"):
        gemini().generate_structured("prompt", Note)


def test_gemini_rejects_an_unfinished_answer_even_if_it_parses(serve) -> None:
    serve(lambda _: completed(VALID_JSON, status="incomplete"))

    with pytest.raises(LLMResponseError, match="'incomplete'"):
        gemini().generate_structured("prompt", Note)


def test_gemini_recovers_from_temporary_failures(serve, waits) -> None:
    requests = serve(failing(503), failing(429, retry_after="5"), answering(VALID_JSON))

    result = gemini(max_retries=2).generate_structured("prompt", Note)

    assert result.success is True
    assert len(requests) == 3
    assert waits == [1, 5]  # own backoff first, then exactly what the provider asked for


@pytest.mark.parametrize("status_code", [429, 503])
def test_gemini_stops_at_the_retry_limit(serve, waits, status_code: int) -> None:
    requests = serve(failing(status_code))

    with pytest.raises(LLMProviderError, match=rf"HTTP {status_code}.*detail.*attempts: 4"):
        gemini(max_retries=3).generate_structured("prompt", Note)

    # Exactly four requests also proves the SDK adds no retries of its own.
    assert len(requests) == 4
    assert waits == [1, 2, 4]


def test_gemini_does_not_retry_permanent_errors(serve, waits) -> None:
    requests = serve(failing(400))

    with pytest.raises(LLMProviderError, match="HTTP 400.*provider detail"):
        gemini(max_retries=2).generate_structured("prompt", Note)

    assert (len(requests), waits) == (1, [])


@pytest.mark.parametrize(
    ("transport_error", "reported_as"),
    [(httpx2.ReadTimeout, "APITimeoutError"), (httpx2.ConnectError, "APIConnectionError")],
)
def test_gemini_retries_transport_failures_within_the_limit(
    serve, waits, transport_error: type[httpx2.TransportError], reported_as: str
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise transport_error("no answer", request=request)

    requests = serve(fail)

    with pytest.raises(LLMProviderError, match=reported_as):
        gemini(max_retries=1).generate_structured("prompt", Note)

    assert (len(requests), waits) == (2, [1])


def test_gemini_accepts_the_longest_permitted_retry_after(serve, waits) -> None:
    serve(failing(429, retry_after="30"), answering(VALID_JSON))

    assert gemini(max_retries=1).generate_structured("prompt", Note).success is True
    assert waits == [30]


@pytest.mark.parametrize("retry_after", ["31", "3600", "Fri, 31 Dec 2100 23:59:59 GMT"])
def test_gemini_refuses_an_excessive_retry_after(serve, waits, retry_after: str) -> None:
    requests = serve(failing(429, retry_after=retry_after))

    with pytest.raises(LLMProviderError, match="asked to wait .* more than the 30 s limit"):
        gemini(max_retries=2).generate_structured("prompt", Note)

    assert (len(requests), waits) == (1, [])


@pytest.mark.parametrize("retry_after", ["", "soon", "-5"])
def test_gemini_ignores_an_unreadable_retry_after(serve, waits, retry_after: str) -> None:
    serve(failing(503, retry_after=retry_after), answering(VALID_JSON))

    assert gemini(max_retries=1).generate_structured("prompt", Note).success is True
    assert waits == [1]


def test_gemini_refuses_a_wait_longer_than_the_remaining_deadline(serve, waits) -> None:
    requests = serve(failing(429, retry_after="20"))

    with pytest.raises(LLMProviderError, match="needs a 20 s wait, but only .* deadline remain"):
        gemini(max_retries=2, deadline_seconds=10).generate_structured("prompt", Note)

    assert (len(requests), waits) == (1, [])


def test_gemini_deadline_cancels_an_attempt_in_progress(monkeypatch: pytest.MonkeyPatch) -> None:
    async def hang(_: httpx2.AsyncHTTPTransport, request: httpx2.Request) -> httpx2.Response:
        await asyncio.Event().wait()  # never answers, and ignores the HTTP timeout

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "handle_async_request", hang)

    with pytest.raises(LLMProviderError, match=r"passed its overall deadline of 0\.2 s"):
        gemini(max_retries=2, deadline_seconds=0.2).generate_structured("prompt", Note)


def test_gemini_errors_never_contain_the_api_key(serve) -> None:
    serve(lambda _: httpx2.Response(400, json={"error": {"message": f"bad key {FAKE_KEY}"}}))

    with pytest.raises(LLMProviderError, match="redacted") as caught:
        gemini().generate_structured("prompt", Note)

    assert FAKE_KEY not in "".join(traceback.format_exception(caught.value))


# --- Factory and network guard --------------------------------------------------


def test_factory_builds_gemini_from_settings_and_requires_a_key() -> None:
    with_key = load_settings(environ={"GEMINI_API_KEY": FAKE_KEY}, env_file=None)
    assert isinstance(create_llm_client(with_key), GeminiClient)

    without_key = load_settings(environ={}, env_file=None)
    with pytest.raises(ConfigurationError, match="GEMINI_API_KEY is not set"):
        create_llm_client(without_key)


def test_network_guard_stops_a_real_provider_call() -> None:
    with pytest.raises(AssertionError, match="Deterministic test tried to"):
        gemini().generate_structured("prompt", Note)
