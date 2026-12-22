"""run.py as a real process: it starts both parts, says what is missing, and stops cleanly."""

import os
import signal
import socket
import subprocess
import sys
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest

import run
from app.config import PROJECT_ROOT, Settings, load_settings
from app.db import connect, initialize_database

CANARY = "made-up-value-0987654321"


def free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def environment(folder: Path, **changes: str) -> dict[str, str]:
    """Blank values hide the settings of the developer's own .env file."""
    blank = {name.upper(): "" for name in Settings.model_fields} | {"GOOGLE_API_KEY": ""}
    values = {
        "DATABASE_PATH": str(folder / "run.db"),
        "API_PORT": str(free_port()),
        "UI_PORT": str(free_port()),
    }
    return os.environ | blank | values | changes


Start = Callable[..., "subprocess.Popen[str]"]


@pytest.fixture
def start() -> Iterator[Start]:
    """Start run.py in a process group of its own, so that it can be stopped alone."""
    processes: list[subprocess.Popen[str]] = []

    def start_process(env: dict[str, str]) -> "subprocess.Popen[str]":
        options: dict[str, Any] = (
            {"creationflags": subprocess.CREATE_NEW_PROCESS_GROUP}
            if sys.platform == "win32"
            else {"start_new_session": True}
        )
        process = subprocess.Popen(  # noqa: S603
            [sys.executable, "-u", "run.py"],
            cwd=PROJECT_ROOT,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            encoding="utf-8",
            **options,
        )
        processes.append(process)
        return process

    yield start_process
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.communicate()


def read_until(process: "subprocess.Popen[str]", text: str) -> str:
    output = ""
    assert process.stdout is not None
    for line in process.stdout:
        output += line
        if text in line:
            return output
    raise AssertionError(f"it ended without {text!r}:\n{output}")


def stop(process: "subprocess.Popen[str]") -> str:
    process.send_signal(signal.CTRL_BREAK_EVENT if sys.platform == "win32" else signal.SIGTERM)
    return process.communicate(timeout=40)[0]


def is_listening(port: str) -> bool:
    with socket.socket() as probe:
        probe.settimeout(0.5)
        return probe.connect_ex(("127.0.0.1", int(port))) == 0


def test_both_parts_start_without_a_key_and_stop_together(tmp_path: Path, start: Start) -> None:
    env = environment(tmp_path)
    process = start(env)

    output = read_until(process, "Stop with Ctrl+C.")

    assert "not configured" in output
    api = f"http://127.0.0.1:{env['API_PORT']}"
    status = httpx.get(f"{api}/status").json()
    assert status["model_configured"] is False
    assert status["next_digest_at"], "the scheduler runs"
    assert httpx.get(f"http://127.0.0.1:{env['UI_PORT']}").status_code == 200
    question = httpx.post(f"{api}/qa/query", json={"question": "Which depots?"})
    assert question.json()["status"] == "not_found", "nothing is stored, so no model is needed"

    output = stop(process)

    assert process.returncode == 0, output
    assert "Stopped." in output
    assert "Traceback" not in output
    assert not is_listening(env["API_PORT"])
    assert not is_listening(env["UI_PORT"])


def test_the_interface_process_gets_no_secret_and_is_stopped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    given: dict[str, Any] = {}

    class Recorder:
        def __init__(self, command: list[str], **options: Any) -> None:
            given.update(options, command=command)

        def poll(self) -> None:
            return None

        def terminate(self) -> None:
            given["stopped"] = True

        def wait(self, _: float) -> None: ...

    monkeypatch.setenv("GEMINI_API_KEY", CANARY)
    monkeypatch.setattr(run.subprocess, "Popen", Recorder)
    monkeypatch.setattr(run, "wait_until_healthy", lambda *_: None)
    settings = load_settings(env_file=None)
    assert settings.gemini_api_key is not None

    with run.running_interface(settings):
        assert "stopped" not in given

    assert given["stopped"]

    assert CANARY not in str(given)
    assert given["env"]["API_BASE_URL"] == "http://127.0.0.1:8000"
    assert CANARY not in run.describe(settings)


def test_a_used_port_is_explained(tmp_path: Path, start: Start) -> None:
    env = environment(tmp_path)
    with socket.socket() as other:
        other.bind(("127.0.0.1", int(env["UI_PORT"])))
        other.listen()
        output, _ = (process := start(env)).communicate(timeout=30)

    assert process.returncode == 1
    assert "NOT RUNNING" in output
    assert "UI_PORT" in output
    assert "Traceback" not in output


def test_an_invalid_setting_is_explained_without_its_value(tmp_path: Path, start: Start) -> None:
    process = start(environment(tmp_path, DIGEST_TIME="teatime"))
    output, _ = process.communicate(timeout=30)

    assert process.returncode == 1
    assert "DIGEST_TIME" in output
    assert "teatime" not in output


def test_an_unknown_database_stops_the_start(tmp_path: Path, start: Start) -> None:
    env = environment(tmp_path)
    initialize_database(Path(env["DATABASE_PATH"]))
    with connect(Path(env["DATABASE_PATH"])) as connection:
        connection.execute("PRAGMA user_version = 99")

    started = time.monotonic()
    process = start(env)
    output, _ = process.communicate(timeout=30)

    assert process.returncode == 1
    assert "schema version 99" in output
    assert "The backend could not start" in output
    assert time.monotonic() - started < 25, "it does not wait for a backend that has ended"


@pytest.mark.parametrize(("host", "warns"), [("127.0.0.1", False), ("192.0.2.7", True)])
def test_an_open_host_is_warned_about(host: str, warns: bool) -> None:
    settings = load_settings(environ={"API_HOST": host}, env_file=None)

    assert ("WARNING" in run.describe(settings)) is warns
