"""Centralized application settings, loaded from the environment and an optional ``.env`` file.

Nothing is read at import time: callers ask for settings explicitly with :func:`load_settings`,
which keeps imports free of side effects and lets tests supply their own values.
"""

import os
from collections.abc import Mapping
from datetime import datetime, time
from pathlib import Path
from typing import Annotated, Literal, Self
from zoneinfo import ZoneInfo

from dotenv import dotenv_values
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    SecretStr,
    ValidationError,
    model_validator,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_ENV_FILE = PROJECT_ROOT / ".env"


class ConfigurationError(Exception):
    """A setting is missing or invalid. The message never contains the rejected value."""


def _parse_clock_time(value: object) -> object:
    """Accept only 24-hour HH:MM text; Pydantic alone would also accept seconds since midnight."""
    if isinstance(value, str):
        try:
            return datetime.strptime(value, "%H:%M").time()
        except ValueError:
            raise ValueError("must be a 24-hour time such as 18:00") from None
    return value


Port = Annotated[int, Field(ge=1, le=65535)]


class Settings(BaseModel):
    """Validated, immutable application settings. Field names are the lower-case variable names."""

    model_config = ConfigDict(frozen=True, extra="ignore", hide_input_in_errors=True)

    llm_provider: Literal["gemini"] = "gemini"
    gemini_api_key: SecretStr | None = None
    gemini_model: str = "gemini-3.5-flash-lite"
    gemini_thinking_level: Literal["minimal", "low", "medium", "high"] = "low"
    llm_timeout_seconds: float = Field(default=110, gt=0, le=600)
    llm_deadline_seconds: float = Field(default=240, gt=0, le=600)
    llm_max_retries: int = Field(default=2, ge=0, le=5)
    llm_max_input_tokens: int = Field(default=8000, ge=2000, le=100_000)

    chunk_target_tokens: int = Field(default=1500, ge=200, le=8000)
    chunk_overlap_percent: int = Field(default=18, ge=0, le=50)
    extraction_max_attempts: int = Field(default=3, ge=1, le=5)
    extraction_deadline_seconds: float = Field(default=1200, gt=0, le=3600)

    chat_batch_messages: int = Field(default=60, ge=1, le=200)

    qa_max_attempts: int = Field(default=2, ge=1, le=5)

    tracker_provider: Literal["mock"] = "mock"

    database_path: Path = Path("var/app.db")
    api_host: str = "127.0.0.1"
    api_port: Port = 8000
    ui_port: Port = 8501

    app_timezone: ZoneInfo = Field(default_factory=lambda: ZoneInfo("Asia/Kolkata"))
    digest_time: Annotated[time, BeforeValidator(_parse_clock_time)] = time(18, 0)

    @model_validator(mode="after")
    def _ports_must_differ(self) -> Self:
        if self.api_port == self.ui_port:
            raise ValueError("API_PORT and UI_PORT must be different")
        return self

    @model_validator(mode="after")
    def _deadlines_must_cover_what_they_contain(self) -> Self:
        if self.llm_deadline_seconds < self.llm_timeout_seconds:
            raise ValueError("LLM_DEADLINE_SECONDS must be at least LLM_TIMEOUT_SECONDS")
        if self.extraction_deadline_seconds < self.llm_deadline_seconds:
            raise ValueError("EXTRACTION_DEADLINE_SECONDS must be at least LLM_DEADLINE_SECONDS")
        return self

    @model_validator(mode="after")
    def _a_chunk_must_fit_into_a_request(self) -> Self:
        if self.chunk_target_tokens * 2 > self.llm_max_input_tokens:
            raise ValueError("CHUNK_TARGET_TOKENS must be at most half of LLM_MAX_INPUT_TOKENS")
        return self

    @property
    def model_id(self) -> str:
        """Provider and model, as recorded with everything a model produced."""
        return f"{self.llm_provider}/{self.gemini_model}"

    def require_gemini_api_key(self) -> str:
        """Return the raw API key, or explain how to configure it.

        Call this only where the provider client is built. The key is optional everywhere else, so
        the backend and the deterministic tests run without credentials.
        """
        if self.gemini_api_key is None:
            raise ConfigurationError(
                "GEMINI_API_KEY is not set. Copy .env.example to .env and add a free-tier key "
                "from https://aistudio.google.com/apikey."
            )
        return self.gemini_api_key.get_secret_value()


def load_settings(
    environ: Mapping[str, str] | None = None, env_file: Path | None = DEFAULT_ENV_FILE
) -> Settings:
    """Build settings from defaults, then ``env_file``, then ``environ`` (highest precedence).

    Blank values count as unset, so an unfilled line copied from ``.env.example`` falls back to its
    default. ``environ`` defaults to the process environment, which is read but never modified.

    Raises:
        ConfigurationError: naming each invalid setting, without echoing any value.
    """
    file_values = dotenv_values(env_file) if env_file is not None else {}
    merged = {**file_values, **(os.environ if environ is None else environ)}

    values = {}
    for field_name in Settings.model_fields:
        raw = (merged.get(field_name.upper()) or "").strip()
        if raw:
            values[field_name] = raw

    try:
        return Settings.model_validate(values)
    except ValidationError as error:
        problems = "; ".join(
            f"{'.'.join(map(str, item['loc'])).upper() or 'settings'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False, include_context=False)
        )
        # `from None` keeps Pydantic's own error, which holds the raw inputs, out of tracebacks.
        raise ConfigurationError(f"Invalid configuration: {problems}") from None
