import tomllib

import pytest
from fastapi.testclient import TestClient

from app import __version__
from app.config import PROJECT_ROOT, ConfigurationError, load_settings
from app.main import create_app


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
