import tomllib
from pathlib import Path

import pytest

from app import __version__
from app.config import PROJECT_ROOT, ConfigurationError, load_settings
from app.main import create_app
from tests.api_client import TestClient


@pytest.fixture
def client() -> TestClient:
    return TestClient(create_app(load_settings(environ={}, env_file=None)))


def test_health_works_without_credentials_and_claims_only_liveness(client: TestClient) -> None:
    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok", "version": __version__}


def test_openapi_documents_only_implemented_endpoints(client: TestClient) -> None:
    paths = client.get("/openapi.json").json()["paths"]

    assert {path: set(methods) for path, methods in paths.items()} == {
        "/health": {"get"},
        "/status": {"get"},
        "/sources": {"get"},
        "/sources/meetings": {"post"},
        "/sources/chats": {"post"},
        "/sources/{source_id}/segments": {"get"},
        "/ingestion-attempts": {"get"},
        "/sources/{source_id}/extraction": {"get", "post"},
        "/proposals": {"get"},
        "/proposals/{proposal_id}": {"get", "patch"},
        "/proposals/{proposal_id}/approve": {"post"},
        "/proposals/{proposal_id}/reject": {"post"},
        "/proposals/{proposal_id}/execute": {"post"},
        "/tracker/recover": {"post"},
        "/tracker/items": {"get"},
        "/tracker/write-attempts": {"get"},
        "/qa/query": {"post"},
        "/digests": {"get", "post"},
        "/digests/{digest_id}": {"get"},
        "/digests/{digest_id}/markdown": {"get"},
        "/digest-runs": {"get"},
    }
    assert client.get("/docs").status_code == 200


def test_invalid_configuration_stops_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("API_PORT", "0")

    with pytest.raises(ConfigurationError, match="API_PORT"):
        create_app()


def test_version_matches_project_metadata() -> None:
    project = tomllib.loads((PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8"))

    assert project["project"]["version"] == __version__


@pytest.mark.parametrize(
    "headers",
    [
        {"Origin": "https://evil.test"},
        {"Origin": "null"},
        {"Origin": "http://127.0.0.1:9999"},
        {"Host": "evil.test:8000"},  # a foreign name that was pointed at this machine
        {"Host": "evil.test:8000", "Origin": "http://evil.test:8000"},
        {"Host": ""},
    ],
)
def test_requests_from_other_websites_are_refused(
    client: TestClient, headers: dict[str, str]
) -> None:
    for method, path in (("GET", "/status"), ("POST", "/tracker/recover"), ("POST", "/digests")):
        response = client.request(method, path, headers=headers)
        assert response.status_code == 403, path
        assert "access-control-allow-origin" not in response.headers


def test_the_own_documentation_page_may_send_requests(client: TestClient) -> None:
    headers = {"Origin": "http://127.0.0.1:8000"}

    assert client.post("/digests", json={}, headers=headers).status_code == 422
    assert client.get("/health", headers={"Host": "localhost:8000"}).status_code == 200


def test_the_status_shows_what_is_configured_but_no_secret(tmp_path: Path) -> None:
    canary = "made-up-value-1234567890"
    environ = {"DATABASE_PATH": str(tmp_path / "s.db"), "GEMINI_API_KEY": canary}
    with TestClient(create_app(load_settings(environ=environ, env_file=None))) as running:
        response = running.get("/status")

    status = response.json()
    assert canary not in response.text
    assert status["model_configured"] is True
    assert (status["digest_time"], status["timezone"]) == ("18:00", "Asia/Kolkata")
    assert status["next_digest_at"].endswith("T18:00:00+05:30")
    assert status["proposals"] == {"pending": 0, "approved": 0, "rejected": 0}
    assert status["channels"] == []


def test_the_status_says_when_the_model_is_not_configured(tmp_path: Path) -> None:
    environ = {"DATABASE_PATH": str(tmp_path / "s.db")}
    with TestClient(create_app(load_settings(environ=environ, env_file=None))) as running:
        assert running.get("/status").json()["model_configured"] is False
