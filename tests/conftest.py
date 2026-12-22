"""Fixtures applied to every deterministic test."""

import socket

import pytest

from app.config import Settings

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(autouse=True)
def block_external_network(monkeypatch: pytest.MonkeyPatch) -> None:
    """Fail any test that tries to leave this machine.

    Loopback stays open because asyncio on Windows opens a local socket pair for its event loop.
    """
    real_connect = socket.socket.connect
    real_getaddrinfo = socket.getaddrinfo

    def guarded_connect(self: socket.socket, address: tuple) -> None:
        if address[0] not in LOOPBACK_HOSTS:
            raise AssertionError(f"Deterministic test tried to connect to {address[0]!r}")
        real_connect(self, address)

    def guarded_getaddrinfo(host: str | None, *args: object, **kwargs: object) -> list:
        if host is not None and host not in LOOPBACK_HOSTS:
            raise AssertionError(f"Deterministic test tried to resolve {host!r}")
        return real_getaddrinfo(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", guarded_connect)
    monkeypatch.setattr(socket, "getaddrinfo", guarded_getaddrinfo)


@pytest.fixture(autouse=True)
def clean_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    """Hide the developer's own settings and API key from every test."""
    for field_name in Settings.model_fields:
        monkeypatch.delenv(field_name.upper(), raising=False)
    monkeypatch.delenv("GOOGLE_API_KEY", raising=False)
