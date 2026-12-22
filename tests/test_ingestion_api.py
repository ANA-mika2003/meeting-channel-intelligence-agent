"""Ingestion through HTTP: same policy as the service, plus request handling."""

import json
from collections.abc import Iterator
from pathlib import Path

import httpx2
import pytest
from fastapi.testclient import TestClient

from app import ingestion
from app.adapters import StreamSource
from app.config import load_settings
from app.main import MAX_UPLOAD_BYTES, create_app
from tests.test_ingestion import GARDEN_TRANSCRIPT, make_metadata


@pytest.fixture
def client(tmp_path: Path) -> Iterator[TestClient]:
    settings = load_settings(environ={"DATABASE_PATH": str(tmp_path / "api.db")}, env_file=None)
    # Server errors become responses, as they would for a real client.
    with TestClient(create_app(settings), raise_server_exceptions=False) as test_client:
        yield test_client


def upload(
    client: TestClient,
    metadata: object,
    transcript: str | bytes = GARDEN_TRANSCRIPT,
    filename: str = "transcript.txt",
    form: dict[str, str] | None = None,
) -> httpx2.Response:
    files = {
        "metadata": ("metadata.json", json.dumps(metadata), "application/json"),
        "transcript": (filename, transcript, "text/plain"),
    }
    return client.post("/sources/meetings", files=files, data=form)


def test_upload_then_inspect_source_segments_and_audit_trail(client: TestClient) -> None:
    response = upload(client, make_metadata())

    assert response.status_code == 201
    assert response.json() == {
        "attempt_id": 1,
        "source_id": "garden-club-01",
        "outcome": "accepted",
        "reason": "stored",
        "segment_count": 2,
        "extraction": None,
        "extraction_problem": response.json()["extraction_problem"],
    }
    assert "GEMINI_API_KEY is not set" in response.json()["extraction_problem"]
    [source] = client.get("/sources").json()["items"]
    assert (source["source_id"], source["segment_count"]) == ("garden-club-01", 2)
    page = client.get("/sources/garden-club-01/segments", params={"limit": 1}).json()
    assert page["items"][0]["text"] == "Shall we start?"
    rest = client.get("/sources/garden-club-01/segments", params={"after": page["next_cursor"]})
    assert [item["text"] for item in rest.json()["items"]] == ["Yes: the roses."]
    assert client.get("/ingestion-attempts").json()["items"][0]["outcome"] == "accepted"


@pytest.mark.parametrize("consent", [False, None, "true", 1])
def test_api_cannot_bypass_consent(
    client: TestClient, monkeypatch: pytest.MonkeyPatch, consent: object
) -> None:
    reads = 0
    real_read = StreamSource.read

    def counting_read(self: StreamSource, max_bytes: int) -> bytes:
        nonlocal reads
        reads += 1
        return real_read(self, max_bytes)

    monkeypatch.setattr(StreamSource, "read", counting_read)

    response = upload(client, make_metadata(consent=consent), form={"consent": "true"})

    assert response.status_code == 403
    assert response.json()["outcome"] == "refused_without_consent"
    assert reads == 1, "only the metadata may be read"
    assert client.get("/sources").json()["items"] == []
    assert client.get("/sources/garden-club-01/segments").status_code == 404


@pytest.mark.parametrize(
    ("changes", "transcript", "status", "outcome"),
    [
        ({}, "", 422, "rejected_as_malformed"),
        ({}, b"\xff\xfe\x00", 422, "rejected_as_malformed"),
        ({"title": ""}, GARDEN_TRANSCRIPT, 422, "rejected_invalid_metadata"),
        ({"status": "normalized"}, GARDEN_TRANSCRIPT, 422, "rejected_invalid_metadata"),
        ({"segment_count": 9}, GARDEN_TRANSCRIPT, 422, "rejected_invalid_metadata"),
    ],
)
def test_rejections_have_a_matching_status_and_store_nothing(
    client: TestClient, changes: dict, transcript: str | bytes, status: int, outcome: str
) -> None:
    response = upload(client, make_metadata(**changes), transcript)

    assert (response.status_code, response.json()["outcome"]) == (status, outcome)
    assert client.get("/sources").json()["items"] == []


def test_repeat_and_conflict_have_different_statuses(client: TestClient) -> None:
    upload(client, make_metadata())

    assert upload(client, make_metadata()).status_code == 200
    assert upload(client, make_metadata(title="Changed")).status_code == 409


@pytest.mark.parametrize("filename", ["../../escape.txt", "C:\\Windows\\x.txt", "a\x00b.txt"])
def test_upload_names_are_ignored_and_never_written(
    client: TestClient, tmp_path: Path, filename: str
) -> None:
    response = upload(client, make_metadata(), filename=filename)

    assert response.status_code == 201
    assert {path.name for path in tmp_path.iterdir()} == {"api.db"}
    assert "escape" not in client.get("/sources").text


def test_extra_form_fields_cannot_set_protected_values(client: TestClient) -> None:
    form = {"status": "approved", "fingerprint": "x", "source_id": "injected"}

    assert upload(client, make_metadata(), form=form).json()["source_id"] == "garden-club-01"
    [source] = client.get("/sources").json()["items"]
    assert source["status"] == "normalized"
    assert len(source["fingerprint"]) == 64


def test_upload_files_are_closed_afterwards(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    streams = []
    real_init = StreamSource.__init__

    def recording_init(self: StreamSource, stream: object) -> None:
        streams.append(stream)
        real_init(self, stream)

    monkeypatch.setattr(StreamSource, "__init__", recording_init)
    upload(client, make_metadata())
    upload(client, make_metadata(consent=False))

    assert len(streams) == 4
    assert all(stream.closed for stream in streams)


def test_oversized_requests_are_refused_before_they_are_parsed(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ingestion, "ingest_meeting", lambda *_: pytest.fail("reached the service"))

    too_large = upload(client, make_metadata(), b"x" * MAX_UPLOAD_BYTES["/sources/meetings"])
    chunked = client.post("/sources/meetings", content=iter([b"x"]))

    assert too_large.status_code == 413
    assert chunked.status_code == 411


def test_wrong_request_shape_is_reported_without_repeating_the_input(client: TestClient) -> None:
    response = client.post(
        "/sources/meetings",
        data={"metadata": "private words"},
        files={"transcript": ("t.txt", "private words")},
    )

    assert response.status_code == 422
    assert "metadata" in response.text
    assert "private" not in response.text


def test_internal_errors_reveal_no_details(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise RuntimeError("secret path C:/private")

    monkeypatch.setattr(ingestion, "ingest_meeting", fail)
    response = upload(client, make_metadata())

    assert response.status_code == 500
    assert response.text == "Internal Server Error"


@pytest.mark.parametrize(
    "path",
    [
        "/sources?limit=0",
        "/sources?limit=201",
        "/ingestion-attempts?limit=100000",
        "/ingestion-attempts?before=99999999999999999999",
        "/sources/garden-club-01/segments?after=-1",
        "/sources/bad%20id/segments",
    ],
)
def test_listing_parameters_are_bounded(client: TestClient, path: str) -> None:
    assert client.get(path).status_code == 422


def test_stored_evidence_has_no_update_or_delete_endpoint(client: TestClient) -> None:
    upload(client, make_metadata())

    for path in ("/sources", "/sources/garden-club-01", "/sources/garden-club-01/segments"):
        for method in ("PUT", "PATCH", "DELETE"):
            assert client.request(method, path).status_code in {404, 405}
