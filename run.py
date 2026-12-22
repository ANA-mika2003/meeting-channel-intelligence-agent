"""Start the application: the backend with its scheduler, and the interface. Stop with Ctrl+C.

    uv run python run.py

The backend runs in a thread of this process, so it always gets the chance to finish its work and
to stop the scheduler. The interface is a second process that knows only the backend's address.
"""

import logging
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx
import uvicorn

from app.config import PROJECT_ROOT, ConfigurationError, Settings, load_settings
from app.main import create_app

START_SECONDS = 60
STOP_SECONDS = 10
SECRETS = ("GEMINI_API_KEY", "GOOGLE_API_KEY")


class StartupError(Exception):
    """The application cannot run. The message says what to do."""


def check_ports(settings: Settings) -> None:
    """Fail with a clear message if another program already uses a port."""
    for name, host, port in (
        ("API_PORT", settings.api_host, settings.api_port),
        ("UI_PORT", "127.0.0.1", settings.ui_port),
    ):
        with socket.socket() as probe:
            if sys.platform == "win32":  # otherwise Windows may allow a second listener
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            else:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                probe.bind((host, port))
            except OSError:
                raise StartupError(
                    f"{host}:{port} cannot be used. Is the application running already? Stop the "
                    f"other program, or set another {name} in the file .env."
                ) from None


def local_url(settings: Settings) -> str:
    """The address of the backend as seen from this machine."""
    host = "127.0.0.1" if settings.api_host == "0.0.0.0" else settings.api_host  # noqa: S104
    return f"http://{host}:{settings.api_port}"


def wait_until_healthy(name: str, url: str, is_alive: Callable[[], bool]) -> None:
    """Wait for an answer from ``url``, but not after the program behind it has ended."""
    deadline = time.monotonic() + START_SECONDS
    with httpx.Client(timeout=2, trust_env=False) as client:
        while time.monotonic() < deadline:
            if not is_alive():
                raise StartupError(f"The {name} could not start. The reason is shown above.")
            try:
                if client.get(url).is_success:
                    return
            except httpx.TransportError:
                pass  # not listening yet
            time.sleep(0.2)
    raise StartupError(f"The {name} did not answer within {START_SECONDS} seconds.")


@contextmanager
def running_backend(settings: Settings) -> Iterator[threading.Thread]:
    """Run the API and the scheduler. Leaving the block waits until both have stopped."""
    server = uvicorn.Server(
        uvicorn.Config(
            create_app(settings),
            host=settings.api_host,
            port=settings.api_port,
            log_level="warning",
            timeout_graceful_shutdown=STOP_SECONDS,
        )
    )
    # A daemon, so that a model request that hangs cannot keep the process alive.
    thread = threading.Thread(target=server.run, name="backend", daemon=True)
    thread.start()
    try:
        wait_until_healthy("backend", f"{local_url(settings)}/health", thread.is_alive)
        yield thread
    finally:
        server.should_exit = True
        thread.join(2 * STOP_SECONDS)


@contextmanager
def running_interface(settings: Settings) -> Iterator[subprocess.Popen[bytes]]:
    """Run Streamlit. It gets the address of the backend, but no secret."""
    environment = {name: value for name, value in os.environ.items() if name not in SECRETS}
    environment["API_BASE_URL"] = local_url(settings)
    command = [sys.executable, "-m", "streamlit", "run", "ui/app.py"]
    command += ["--server.port", str(settings.ui_port)]
    process = subprocess.Popen(command, cwd=PROJECT_ROOT, env=environment)  # noqa: S603
    try:
        url = f"http://127.0.0.1:{settings.ui_port}/_stcore/health"
        wait_until_healthy("interface", url, lambda: process.poll() is None)
        yield process
    finally:
        process.terminate()  # it holds no data
        try:
            process.wait(STOP_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()


def describe(settings: Settings) -> str:
    """Say where everything is and what is missing."""
    lines = [
        "",
        f"Interface:    http://127.0.0.1:{settings.ui_port}",
        f"API:          {local_url(settings)}/docs",
        f"Database:     {settings.database_path}",
        f"Daily digest: {settings.digest_time:%H:%M} ({settings.app_timezone.key})",
    ]
    if settings.gemini_api_key is None:
        lines.append(
            "Model:        not configured. Extraction, chat classification and questions are not "
            "available.\n              Set GEMINI_API_KEY in the file .env to use them."
        )
    else:
        lines.append(f"Model:        {settings.model_id}. Send synthetic data only.")
    if settings.api_host not in ("127.0.0.1", "localhost"):
        lines.append(
            "WARNING:      API_HOST opens the API to other computers, and there is no login."
        )
    return "\n".join([*lines, "", "Stop with Ctrl+C."])


def _stop(*_: object) -> None:
    raise KeyboardInterrupt


def main() -> int:
    """Run until Ctrl+C. Returns 0 after a normal stop and 1 if something could not run."""
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    logging.getLogger("app").setLevel(logging.INFO)  # tells about each scheduled digest
    signal.signal(signal.SIGTERM, _stop)
    if sys.platform == "win32":
        signal.signal(signal.SIGBREAK, _stop)
    try:
        settings = load_settings()
        check_ports(settings)
        with running_backend(settings) as backend, running_interface(settings) as interface:
            print(describe(settings), flush=True)
            while backend.is_alive() and interface.poll() is None:
                time.sleep(0.5)
        raise StartupError("A part of the application has ended unexpectedly, so all was stopped.")
    except KeyboardInterrupt:
        print("Stopped.")
        return 0
    except (ConfigurationError, StartupError) as error:
        print(f"NOT RUNNING: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
