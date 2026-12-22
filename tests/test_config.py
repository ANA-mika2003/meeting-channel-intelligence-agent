import re
from datetime import time
from pathlib import Path

import pytest

from app.config import PROJECT_ROOT, ConfigurationError, Settings, load_settings

FAKE_KEY = "fake-key-for-tests-only"


def load(**environ: str) -> Settings:
    """Load settings from the given variables only, ignoring any real .env file."""
    return load_settings(environ=environ, env_file=None)


def test_defaults_are_safe_and_local() -> None:
    settings = load()

    assert settings.llm_provider == "gemini"
    assert settings.gemini_api_key is None
    assert settings.api_host == "127.0.0.1"
    assert (settings.api_port, settings.ui_port) == (8000, 8501)
    assert settings.app_timezone.key == "Asia/Kolkata"
    assert settings.digest_time == time(18, 0)
    assert not settings.database_path.is_absolute()


def test_environment_overrides_env_file_and_blank_means_unset(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("API_PORT=9001\nUI_PORT=9002\nGEMINI_API_KEY=\n", encoding="utf-8")

    settings = load_settings(environ={"API_PORT": "9100"}, env_file=env_file)

    assert settings.api_port == 9100
    assert settings.ui_port == 9002
    assert settings.gemini_api_key is None


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("LLM_PROVIDER", "unknown"),
        ("API_PORT", "0"),
        ("API_PORT", "not-a-port"),
        ("APP_TIMEZONE", "Mars/Olympus"),
        ("DIGEST_TIME", "25:00"),
        ("DIGEST_TIME", "64800"),
        ("LLM_TIMEOUT_SECONDS", "0"),
        ("LLM_DEADLINE_SECONDS", "0"),
        ("LLM_MAX_RETRIES", "-1"),
        ("LLM_MAX_RETRIES", "100"),
    ],
)
def test_invalid_value_is_rejected_by_name(name: str, value: str) -> None:
    with pytest.raises(ConfigurationError, match=name):
        load(**{name: value})


def test_ports_must_differ() -> None:
    with pytest.raises(ConfigurationError, match="API_PORT and UI_PORT must be different"):
        load(API_PORT="8501")


def test_deadline_must_cover_one_attempt() -> None:
    with pytest.raises(ConfigurationError, match="LLM_DEADLINE_SECONDS must be at least"):
        load(LLM_TIMEOUT_SECONDS="60", LLM_DEADLINE_SECONDS="59")


def test_missing_key_is_reported_only_when_the_provider_needs_it() -> None:
    settings = load()

    with pytest.raises(ConfigurationError, match="GEMINI_API_KEY is not set"):
        settings.require_gemini_api_key()


def test_key_is_available_to_the_provider_but_hidden_everywhere_else() -> None:
    settings = load(GEMINI_API_KEY=FAKE_KEY)

    assert settings.require_gemini_api_key() == FAKE_KEY
    for rendered in (repr(settings), str(settings), settings.model_dump_json()):
        assert FAKE_KEY not in rendered


def test_key_is_not_exposed_by_configuration_errors() -> None:
    # The port check validates the whole model, so Pydantic's own error would hold every input.
    with pytest.raises(ConfigurationError) as caught:
        load(GEMINI_API_KEY=FAKE_KEY, API_PORT="8501")

    assert FAKE_KEY not in str(caught.value)
    assert caught.value.__cause__ is None
    assert caught.value.__suppress_context__


def test_env_example_lists_every_setting_with_its_default() -> None:
    example = PROJECT_ROOT / ".env.example"
    names = re.findall(r"^([A-Z_]+)=", example.read_text(encoding="utf-8"), flags=re.MULTILINE)

    assert set(names) == {field_name.upper() for field_name in Settings.model_fields}
    assert load_settings(environ={}, env_file=example) == load()
