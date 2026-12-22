"""Check connectivity and structured output with ONE request to the real configured model.

Run by hand; pytest never collects it. It proves the adapter works against the live provider and
says nothing about model quality. The input is synthetic and unrelated to the golden dataset.

Exit codes: 0 passed, 1 failed, 2 not executed because of missing or invalid configuration.
"""

import sys
import time

from pydantic import BaseModel

from app.adapters import LLMError, LLMResponseError, create_llm_client
from app.config import ConfigurationError, load_settings

PROMPT = (
    "Summarize this note in one short sentence and set success to true.\n"
    "Note: The office plants were watered on Monday and look healthy."
)


class SmokeResult(BaseModel):
    summary: str
    success: bool


def main() -> int:
    try:
        settings = load_settings()
        client = create_llm_client(settings)
    except ConfigurationError as error:
        print(f"NOT EXECUTED: {error}")
        return 2

    print(f"provider:          {settings.llm_provider}")
    print(f"model:             {settings.gemini_model}")
    started = time.perf_counter()
    try:
        result = client.generate_structured(PROMPT, SmokeResult)
        error = None
    except LLMError as caught:
        result, error = None, caught
    latency = time.perf_counter() - started

    # A response error means the call itself worked but its content was unusable.
    call_succeeded = error is None or isinstance(error, LLMResponseError)
    print(f"call succeeded:    {'yes' if call_succeeded else 'no'}")
    print(f"schema validated:  {'yes' if error is None else 'no'}")
    print(f"latency (seconds): {latency:.2f}")
    if error is not None:
        print(f"error:             {error}")
        return 1
    print(f"response:          {result.model_dump_json()}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
