"""Interfaces to external systems, their implementations and the factories that choose between them.

Business code depends on the :class:`LLMClient` protocol, never on a provider. Model output is only
ever returned as validated data: the interface has no way to pass tools to the model.
"""

from typing import Protocol

from google import genai
from google.genai import types

# The SDK exposes no public name for the errors its Interactions API raises. The offline adapter
# tests run the real SDK, so an upgrade that moves this class fails there first.
from google.genai._interactions import APIError
from pydantic import BaseModel, ValidationError

from app.config import Settings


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


class GeminiClient:
    """:class:`LLMClient` backed by the Gemini Interactions API.

    ``timeout_seconds`` limits each attempt. The SDK makes at most ``max_retries`` extra attempts,
    and only for temporary HTTP errors (rate limits, server errors): timeouts and connection errors
    fail at once. It obeys the server's ``Retry-After`` wait, which has no upper limit. Correcting
    a badly formed answer is the caller's decision, because only the caller knows what to change.
    """

    def __init__(self, api_key: str, model: str, timeout_seconds: float, max_retries: int) -> None:
        self._api_key = api_key
        self._model = model
        self._client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=int(timeout_seconds * 1000),  # the SDK expects milliseconds
                # The SDK counts the original request as an attempt.
                retry_options=types.HttpRetryOptions(attempts=max_retries + 1),
            ),
        )

    def generate_structured[ResponseT: BaseModel](
        self, prompt: str, response_schema: type[ResponseT]
    ) -> ResponseT:
        """See :meth:`LLMClient.generate_structured`."""
        try:
            interaction = self._client.interactions.create(
                model=self._model,
                input=prompt,
                response_format={
                    "type": "text",
                    "mime_type": "application/json",
                    "schema": response_schema.model_json_schema(),
                },
                store=False,  # the API otherwise keeps prompts and answers on Google's servers
                automatic_continuation=False,  # one call must not become several hidden requests
            )
        except APIError as error:
            status = f"HTTP {error.status_code}" if error.status_code else type(error).__name__
            detail = str(error).replace(self._api_key, "[redacted]")
            # `from None` because the SDK error carries the request, including its key header.
            raise LLMProviderError(
                f"Gemini request failed for model {self._model} ({status}): {detail}"
            ) from None

        raw_output = interaction.output_text or ""
        if interaction.status != "completed":
            raise LLMResponseError(
                f"Gemini stopped with status {interaction.status!r} before finishing", raw_output
            )
        return parse_structured_response(raw_output, response_schema)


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
        max_retries=settings.llm_max_retries,
    )
