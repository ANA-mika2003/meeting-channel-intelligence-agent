"""Test doubles for external systems."""

from pydantic import BaseModel

from app.adapters import parse_structured_response


class FakeLLMClient:
    """An ``LLMClient`` that replays scripted raw answers through the real validation step."""

    def __init__(self, *raw_outputs: str) -> None:
        self._raw_outputs = list(raw_outputs)
        self.prompts: list[str] = []

    def generate_structured[ResponseT: BaseModel](
        self, prompt: str, response_schema: type[ResponseT]
    ) -> ResponseT:
        self.prompts.append(prompt)
        if not self._raw_outputs:
            raise AssertionError("FakeLLMClient was called more often than the test scripted")
        return parse_structured_response(self._raw_outputs.pop(0), response_schema)
