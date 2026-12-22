"""Adapter contract tests. The Gemini tests run the real SDK against a fake HTTP transport."""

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
def serve(monkeypatch: pytest.MonkeyPatch) -> Callable[[Handler], list[httpx2.Request]]:
    """Answer the SDK's HTTP requests with a handler, and record them."""

    def install(handler: Handler) -> list[httpx2.Request]:
        requests: list[httpx2.Request] = []

        def handle(_: httpx2.HTTPTransport, request: httpx2.Request) -> httpx2.Response:
            requests.append(request)
            response = handler(request)
            response.request = request
            return response

        monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", handle)
        monkeypatch.setattr("time.sleep", lambda _: None)  # skip the SDK's retry backoff
        return requests

    return install


def gemini(max_retries: int = 0) -> GeminiClient:
    return GeminiClient(FAKE_KEY, "test-model", timeout_seconds=7, max_retries=max_retries)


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


@pytest.mark.parametrize(("status_code", "expected_requests"), [(429, 3), (503, 3), (400, 1)])
def test_gemini_retries_only_temporary_errors_and_stops(
    serve, status_code: int, expected_requests: int
) -> None:
    requests = serve(
        lambda _: httpx2.Response(status_code, json={"error": {"message": "provider detail"}})
    )

    with pytest.raises(LLMProviderError, match=f"HTTP {status_code}.*provider detail"):
        gemini(max_retries=2).generate_structured("prompt", Note)

    assert len(requests) == expected_requests


@pytest.mark.parametrize(
    ("transport_error", "reported_as"),
    [(httpx2.ReadTimeout, "APITimeoutError"), (httpx2.ConnectError, "APIConnectionError")],
)
def test_gemini_reports_transport_failures_without_retrying(
    serve, transport_error: type[httpx2.TransportError], reported_as: str
) -> None:
    def fail(request: httpx2.Request) -> httpx2.Response:
        raise transport_error("no answer", request=request)

    requests = serve(fail)

    with pytest.raises(LLMProviderError, match=reported_as):
        gemini(max_retries=2).generate_structured("prompt", Note)

    assert len(requests) == 1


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
