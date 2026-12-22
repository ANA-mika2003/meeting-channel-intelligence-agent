"""The HTTP test client, under the host name that a browser on this machine would use."""

from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient as _TestClient


class TestClient(_TestClient):
    """The API refuses the default host name ``testserver``, as it does any unknown name."""

    __test__ = False  # not a group of tests, in spite of its name

    def __init__(self, app: FastAPI, **options: Any) -> None:
        super().__init__(app, base_url="http://127.0.0.1:8000", **options)
