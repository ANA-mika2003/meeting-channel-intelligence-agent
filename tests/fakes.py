"""Test doubles for external systems."""

import json
from collections.abc import Callable
from typing import Any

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


class SortingClient:
    """Plays the model for chat messages: answers each prompt from the messages shown in it.

    ``label_of`` gets a message as it appears in the prompt. ``script`` disturbs the first answers:
    an exception is raised, a text is returned as the raw answer, and a function gets the correct
    entries and returns those to send instead. ``None`` leaves the answer as it is.
    """

    def __init__(self, label_of: Callable[[dict[str, Any]], str], *script: Any) -> None:
        self._label_of = label_of
        self._script = list(script)
        self.prompts: list[str] = []

    def generate_structured[ResponseT: BaseModel](
        self, prompt: str, response_schema: type[ResponseT]
    ) -> ResponseT:
        self.prompts.append(prompt)
        step = self._script.pop(0) if self._script else None
        if isinstance(step, Exception):
            raise step
        if isinstance(step, str):
            return parse_structured_response(step, response_schema)
        entries = [
            {"message": line["message"], "label": self._label_of(line), "confidence": "high"}
            for line in shown_messages(prompt)
            if line["classify"]
        ]
        answer = {"labels": step(entries) if step else entries}
        return parse_structured_response(json.dumps(answer), response_schema)


def shown_messages(prompt: str) -> list[dict[str, Any]]:
    """The message lines of a classification prompt."""
    return [json.loads(line) for line in prompt.splitlines() if line.startswith('{"message"')]
