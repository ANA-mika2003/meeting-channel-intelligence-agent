"""Storing extraction results: only pending, only grounded, never twice."""

import hashlib
import io
import json
import sqlite3
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app import proposals
from app.adapters import LLMProviderError, StreamSource
from app.config import Settings, load_settings
from app.db import connect, initialize_database
from app.ingestion import ingest_meeting
from app.main import create_app
from app.proposals import get_proposal, latest_run, list_proposals, process_source
from app.schemas import RunStatus
from tests.api_client import TestClient
from tests.test_extraction import NO_LINKS, ScriptedClient, answer, small_settings
from tests.test_grounding import (
    COMPOST,
    FENCE,
    LINES,
    PARTICIPANTS,
    RECAP_FENCE,
    decision,
    quote,
    risk,
)
from tests.test_ingestion import make_metadata

GARDEN = "garden-club-01"
TRANSCRIPT = "\n".join(
    f"[00:00:{min(n, 6) if n < 8 else n:02}] {speaker}: {text}"
    for n, (speaker, text) in enumerate(LINES, start=1)
)
METADATA = make_metadata(
    started_at="2026-03-04T18:00:00+00:00", participants=[{"name": name} for name in PARTICIPANTS]
)
PATHS = decision("Use gravel paths", quote(6))
PUMP = risk("The pump fails and the seedlings die", quote(8))
SETTINGS = load_settings(environ={}, env_file=None)


def as_source(text: str) -> StreamSource:
    return StreamSource(io.BytesIO(text.encode()))


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "test.db"
    initialize_database(path)
    ingest_meeting(path, as_source(json.dumps(METADATA)), as_source(TRANSCRIPT))
    return path


def rows(database: Path, query: str) -> list[tuple]:
    with connect(database) as connection:
        return [tuple(row) for row in connection.execute(query)]


# --- What is stored ------------------------------------------------------------------


def test_findings_are_stored_as_pending_with_evidence_and_original_output(database: Path) -> None:
    client = ScriptedClient(answer(actions=[FENCE], decisions=[PATHS], risks=[PUMP]))

    run, is_new = process_source(database, GARDEN, client, SETTINGS)

    assert (run.status, run.proposals, run.model_calls, is_new) == (RunStatus.SUCCEEDED, 3, 1, True)
    assert run.model == "gemini/gemini-3.5-flash-lite"
    assert "actions-" in run.prompt_version
    stored = list_proposals(database, limit=10).items
    assert [(p.kind, p.status, p.revision) for p in stored] == [
        ("action", "pending", 1),
        ("decision", "pending", 1),
        ("risk", "pending", 1),
    ]
    detail = get_proposal(database, stored[0].proposal_id)
    assert detail.original_output == [{"kind": "action", **FENCE}]
    assert (detail.payload.owner, detail.payload.due_date) == ("Dan Fox", "2026-03-05")
    first = detail.evidence[0]
    assert (first.segment_id, first.timestamp, first.speaker, first.quote) == (
        f"{GARDEN}:00003",
        "00:00:03",
        "Ana Lima",
        LINES[2][1],
    )
    [(payload_json, digest)] = rows(
        database, "SELECT payload_json, payload_sha256 FROM proposal_revisions LIMIT 1"
    )
    assert digest == hashlib.sha256(payload_json.encode()).hexdigest() == detail.payload_sha256


def test_every_model_answer_is_kept_even_a_rejected_one(database: Path) -> None:
    process_source(database, GARDEN, ScriptedClient("not json", answer(actions=[FENCE])), SETTINGS)

    calls = rows(database, "SELECT attempt, raw_output, problems_json FROM model_calls")
    assert calls[0][:2] == (1, "not json")
    assert "does not match" in calls[0][2]
    assert json.loads(calls[1][1])["actions"] == [FENCE]


def test_a_deferral_is_not_proposed_but_kept_with_its_quote(database: Path) -> None:
    put_off = decision("Gravel paths wait until autumn", quote(10), standing="deferred")

    run, _ = process_source(database, GARDEN, ScriptedClient(answer(decisions=[put_off])), SETTINGS)

    assert run.status is RunStatus.EMPTY
    assert list_proposals(database, limit=10).items == []
    [finding] = latest_run(database, GARDEN).set_aside
    assert (finding.reason, finding.evidence[0].quote) == ("deferred", LINES[9][1])


# --- Outcomes -------------------------------------------------------------------------


def test_empty_partial_and_failed_are_different_outcomes(database: Path) -> None:
    invented = answer(actions=[FENCE | {"evidence": quote(3, "invented")}])
    runs = {}
    for name, script in {
        "failed": [LLMProviderError("HTTP 503")],
        "partial": [invented, invented, invented],
    }.items():
        runs[name], _ = process_source(database, GARDEN, ScriptedClient(*script), SETTINGS)

    assert {name: run.status.value for name, run in runs.items()} == {
        "failed": "failed",
        "partial": "partial",
    }
    assert "HTTP 503" in runs["failed"].chunks[0].problem
    assert "not a literal part" in runs["partial"].chunks[0].dropped[0]


def test_an_unexpected_error_releases_the_source_and_keeps_the_answers(database: Path) -> None:
    client = ScriptedClient("not json", RuntimeError("private detail"))

    with pytest.raises(RuntimeError):
        process_source(database, GARDEN, client, SETTINGS)

    run = latest_run(database, GARDEN)
    assert (run.status, run.problems) == (RunStatus.FAILED, ["processing stopped: RuntimeError"])
    assert run.model_calls == 2
    assert rows(database, "SELECT raw_output FROM model_calls") == [("not json",), (None,)]
    retried, _ = process_source(database, GARDEN, ScriptedClient(answer()), SETTINGS)
    assert retried.status is RunStatus.EMPTY


def test_consent_is_read_again_before_every_model_call(database: Path) -> None:
    class RevokingClient(ScriptedClient):
        """Withdraws consent in the database while the first call is in progress."""

        def generate_structured(self, prompt: str, response_schema: type) -> Any:
            with connect(database) as connection:
                connection.execute("DROP TRIGGER sources_no_update")
                connection.execute("PRAGMA ignore_check_constraints = ON")
                connection.execute("UPDATE sources SET consent = 0")
            return super().generate_structured(prompt, response_schema)

    client = RevokingClient("not json", answer(actions=[FENCE]))

    with pytest.raises(proposals.ConsentMissingError):
        process_source(database, GARDEN, client, SETTINGS)
    with pytest.raises(proposals.ConsentMissingError):
        process_source(database, GARDEN, client, SETTINGS)

    assert len(client.prompts) == 1
    assert list_proposals(database, limit=10).items == []


# --- Repeats and concurrency --------------------------------------------------------------


@pytest.mark.parametrize("findings", [{"actions": [FENCE]}, {}])
def test_a_processed_source_is_never_sent_again(database: Path, findings: dict) -> None:
    first, _ = process_source(database, GARDEN, ScriptedClient(answer(**findings)), SETTINGS)

    second, is_new = process_source(database, GARDEN, ScriptedClient(), SETTINGS)

    assert (second, is_new) == (first, False)
    assert len(list_proposals(database, limit=10).items) == len(findings)


def split_settings() -> Settings:
    return small_settings(CHUNK_TARGET_TOKENS="200", CHUNK_OVERLAP_PERCENT="0")


def test_after_a_partial_run_only_the_missing_part_is_processed(database: Path) -> None:
    down = LLMProviderError("HTTP 503")
    first, _ = process_source(
        database, GARDEN, ScriptedClient(answer(actions=[FENCE]), down), split_settings()
    )
    before = list_proposals(database, limit=10).items
    assert (first.status, len(before)) == (RunStatus.PARTIAL, 1)

    client = ScriptedClient(answer(risks=[PUMP]), NO_LINKS)
    second, _ = process_source(database, GARDEN, client, split_settings())

    assert (second.status, second.proposals) == (RunStatus.SUCCEEDED, 1)
    assert [chunk.first_segment for chunk in second.chunks] == [first.chunks[1].first_segment]
    after = list_proposals(database, limit=10).items
    assert (len(after), after[0]) == (2, before[0]), "the stored proposal is unchanged"
    assert LINES[0][1] not in client.prompts[0]


def test_a_repeat_of_a_stored_proposal_is_recognized(database: Path) -> None:
    down = LLMProviderError("HTTP 503")
    process_source(
        database, GARDEN, ScriptedClient(answer(actions=[FENCE]), down), split_settings()
    )
    links = '{"links": [{"candidate": 2, "same_as": 1, "overturned_by": null}]}'

    run, _ = process_source(
        database, GARDEN, ScriptedClient(answer(actions=[RECAP_FENCE]), links), split_settings()
    )

    assert (run.status, run.proposals) == (RunStatus.SUCCEEDED, 0)
    assert len(list_proposals(database, limit=10).items) == 1


def test_a_later_reversal_is_reported_but_does_not_change_a_stored_proposal(database: Path) -> None:
    down = LLMProviderError("HTTP 503")
    process_source(
        database, GARDEN, ScriptedClient(answer(decisions=[PATHS]), down), split_settings()
    )
    put_off = decision("Gravel paths wait until autumn", quote(10), standing="deferred")
    links = '{"links": [{"candidate": 1, "same_as": null, "overturned_by": 2}]}'

    run, _ = process_source(
        database, GARDEN, ScriptedClient(answer(decisions=[put_off]), links), split_settings()
    )

    assert run.problems == ["proposal 1 may be out of date: overturned later"]
    assert list_proposals(database, limit=10).items[0].status == "pending"


def test_simultaneous_requests_process_a_source_once(database: Path) -> None:
    started, release = threading.Event(), threading.Event()

    class SlowClient(ScriptedClient):
        def generate_structured(self, prompt: str, response_schema: type) -> Any:
            started.set()
            assert release.wait(10)
            return super().generate_structured(prompt, response_schema)

    slow = SlowClient(answer(actions=[FENCE]))
    worker = threading.Thread(target=process_source, args=(database, GARDEN, slow, SETTINGS))
    worker.start()
    assert started.wait(10)
    try:
        with pytest.raises(proposals.AlreadyRunningError):
            process_source(database, GARDEN, ScriptedClient(), SETTINGS)
    finally:
        release.set()
        worker.join(10)

    assert len(list_proposals(database, limit=10).items) == 1


def test_a_crashed_run_can_be_replaced_after_it_expires(database: Path) -> None:
    with connect(database) as connection:
        connection.execute(
            "INSERT INTO extraction_runs (source_id, started_at, expires_at, model,"
            " prompt_version, prompt_sha256) VALUES (?, 'x', 1.0, 'm', 'v', 'h')",
            (GARDEN,),
        )

    run, _ = process_source(database, GARDEN, ScriptedClient(answer()), SETTINGS)

    assert (run.run_id, run.status) == (2, RunStatus.EMPTY)
    assert rows(database, "SELECT status FROM extraction_runs WHERE run_id = 1") == [("failed",)]


# --- The database as the last line of defence ------------------------------------------------


def test_the_database_refuses_a_quote_that_is_not_in_the_segment(database: Path) -> None:
    process_source(database, GARDEN, ScriptedClient(answer(actions=[FENCE])), SETTINGS)
    other = json.dumps(METADATA | {"source_id": "other-club"})
    ingest_meeting(database, as_source(other), as_source(TRANSCRIPT + "\n[00:00:20] Bo Chen: Bye."))
    insert = "INSERT INTO proposal_evidence VALUES (1, 99, 'evidence', ?, ?)"

    for segment_id, text in [
        (f"{GARDEN}:00003", "Dan Fox will paint"),
        (f"{GARDEN}:00004", "paint the fence"),
        ("other-club:00003", "paint the fence"),
        ("missing:00001", "paint the fence"),
    ]:
        with connect(database) as connection, pytest.raises(sqlite3.IntegrityError):
            connection.execute(insert, (segment_id, text))
    with connect(database) as connection:
        connection.execute(insert, (f"{GARDEN}:00003", "paint the fence"))


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE proposals SET original_json = '[]'",
        "UPDATE proposals SET status = 'approved'",
        "UPDATE proposal_revisions SET payload_json = '{}'",
        "UPDATE proposal_evidence SET quote = 'fence'",
        "UPDATE model_calls SET raw_output = 'x'",
        "UPDATE extraction_runs SET status = 'empty'",
        "DELETE FROM proposal_evidence",
        "DELETE FROM proposal_revisions",
        "DELETE FROM proposals",
        "DELETE FROM model_calls",
        "DELETE FROM extraction_runs",
        "INSERT INTO proposals SELECT 99, source_id, run_id, 'x', original_json, created_at,"
        " 'approved', 1, kind FROM proposals",
        "INSERT INTO proposals SELECT 99, source_id, run_id, identity_sha256, original_json,"
        " created_at, status, 1, kind FROM proposals",
    ],
)
def test_stored_results_cannot_be_changed_deleted_approved_or_repeated(
    database: Path, statement: str
) -> None:
    process_source(database, GARDEN, ScriptedClient(answer(actions=[FENCE])), SETTINGS)

    with connect(database) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(statement)


def test_a_failure_while_storing_leaves_no_partial_result(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_insert = proposals._insert_proposal
    calls = iter([None, sqlite3.OperationalError("disk full")])

    def failing_insert(*arguments: Any) -> None:
        if error := next(calls):
            raise error
        real_insert(*arguments)

    monkeypatch.setattr(proposals, "_insert_proposal", failing_insert)
    with pytest.raises(sqlite3.OperationalError):
        process_source(
            database,
            GARDEN,
            ScriptedClient(answer(actions=[COMPOST, FENCE])),
            SETTINGS,
        )

    assert rows(database, "SELECT count(*) FROM proposals") == [(0,)]
    assert latest_run(database, GARDEN).status is RunStatus.FAILED


# --- HTTP --------------------------------------------------------------------------------------


def make_client(tmp_path: Path, model: ScriptedClient | None) -> TestClient:
    settings = load_settings(environ={"DATABASE_PATH": str(tmp_path / "api.db")}, env_file=None)
    return TestClient(create_app(settings, model), raise_server_exceptions=False)


def upload(client: TestClient, **changes: Any) -> Any:
    files = {"metadata": json.dumps(METADATA | changes), "transcript": TRANSCRIPT}
    return client.post("/sources/meetings", files=files)


@pytest.fixture
def model() -> ScriptedClient:
    return ScriptedClient(answer(actions=[COMPOST, FENCE]))


@pytest.fixture
def client(tmp_path: Path, model: ScriptedClient) -> Iterator[TestClient]:
    with make_client(tmp_path, model) as test_client:
        yield test_client


def test_a_new_upload_is_extracted_once_and_can_be_inspected(
    client: TestClient, model: ScriptedClient
) -> None:
    first, repeat = upload(client), upload(client)

    assert first.status_code == 201
    assert (first.json()["extraction"]["status"], first.json()["extraction"]["proposals"]) == (
        "succeeded",
        2,
    )
    assert (repeat.status_code, repeat.json()["extraction"]) == (200, None)
    assert client.post(f"/sources/{GARDEN}/extraction").status_code == 200
    assert len(model.prompts) == 1

    page = client.get("/proposals", params={"limit": 1, "source_id": GARDEN}).json()
    assert page["items"][0]["payload"]["owner"] == "Bo Chen"
    rest = client.get("/proposals", params={"after": page["next_cursor"]}).json()
    assert (len(rest["items"]), rest["next_cursor"]) == (1, None)
    detail = client.get("/proposals/2").json()
    assert detail["original_output"][0]["description"] == "Paint the fence"
    assert client.get(f"/sources/{GARDEN}/extraction").json()["run_id"] == 1


def test_a_refused_upload_never_reaches_the_model(
    client: TestClient, model: ScriptedClient
) -> None:
    response = upload(client, consent=False)

    assert response.status_code == 403
    assert response.json()["extraction"] is None
    assert model.prompts == []
    assert client.post(f"/sources/{GARDEN}/extraction").status_code == 404


def test_a_model_failure_keeps_the_source_and_can_be_repeated(tmp_path: Path) -> None:
    down = LLMProviderError("HTTP 503")
    with make_client(tmp_path, ScriptedClient(down, down, answer(actions=[FENCE]))) as client:
        uploaded = upload(client)
        failed = client.post(f"/sources/{GARDEN}/extraction")
        repeated = client.post(f"/sources/{GARDEN}/extraction")

    assert (uploaded.status_code, uploaded.json()["extraction"]["status"]) == (201, "failed")
    assert (failed.status_code, failed.json()["status"]) == (502, "failed")
    assert (repeated.status_code, repeated.json()["status"]) == (201, "succeeded")


def test_without_a_key_sources_are_stored_and_extraction_says_why(tmp_path: Path) -> None:
    with make_client(tmp_path, None) as client:
        uploaded = upload(client)
        response = client.post(f"/sources/{GARDEN}/extraction")

    assert uploaded.status_code == 201
    assert response.status_code == 503
    assert "GEMINI_API_KEY" in response.json()["detail"]


def test_there_is_no_way_to_create_or_delete_proposals_and_parameters_are_checked(
    client: TestClient,
) -> None:
    upload(client)

    for method in ("POST", "PUT", "DELETE"):
        for path in ("/proposals", "/proposals/1"):
            assert client.request(method, path).status_code == 405
    assert client.get("/proposals/99").status_code == 404
    assert client.get("/sources/unknown-01/extraction").status_code == 404
    for path in (
        "/proposals/0",
        "/proposals?limit=0",
        "/proposals?source_id=a%20b",
        "/proposals?status=done",
    ):
        assert client.get(path).status_code == 422
