"""Whole workflows: interface, real HTTP server, services, database and scheduler together.

Only the model is scripted, so these tests show that the parts fit and that no way around the rules
exists. They say nothing about the quality of model answers.
"""

import json
import logging
from collections.abc import Iterator
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import patch
from zoneinfo import ZoneInfo

import httpx
import pytest

import seed
from app.adapters import LLMProviderError
from app.config import Settings
from app.ingestion import MAX_TRANSCRIPT_BYTES
from app.scheduler import run_due_digests
from tests.test_extraction import NO_LINKS, ScriptedClient, answer
from tests.test_grounding import action, decision, risk
from tests.test_proposals import METADATA, TRANSCRIPT
from tests.test_qa import PassageClient
from tests.test_ui import (
    FENCE_ID,
    Backend,
    ModelDouble,
    ask,
    choose,
    click,
    everything_shown,
    field,
    open_page,
    settings_in,
    upload_meeting,
)

CANARY = "made-up-key-1234567890"


def noon_somewhere(now: datetime) -> str:
    """A time zone in which it is about noon, so that no test runs across midnight."""
    return f"Etc/GMT{now.hour - 12:+d}"


@pytest.fixture
def demo_settings(tmp_path: Path) -> Settings:
    """The digest is due a few minutes from now, as in a demonstration."""
    now = datetime.now(UTC)
    zone = noon_somewhere(now)
    due = (now + timedelta(minutes=5)).astimezone(ZoneInfo(zone))
    return settings_in(
        tmp_path, APP_TIMEZONE=zone, DIGEST_TIME=f"{due:%H:%M}", GEMINI_API_KEY=CANARY
    )


@pytest.fixture
def demo(demo_settings: Settings) -> Iterator[Backend]:
    with Backend(demo_settings, ModelDouble()) as running:
        yield running


def said(folder: Path, segment: int, value: str | None = None) -> dict[str, object]:
    """Quote a whole line of the demo transcript."""
    line = (folder / "meeting.txt").read_text(encoding="utf-8").splitlines()[segment - 1]
    text = line.partition(": ")[2]
    return {"segment": segment, "quote": text} | ({} if value is None else {"value": value})


def script_demo_day(model: ModelDouble, folder: Path) -> None:
    lists, sessions, scanner = (said(folder, segment) for segment in (6, 5, 10))
    owner = said(folder, 6, "Marek Nowak")
    model.extraction = ScriptedClient(
        answer(
            actions=[action("Send the shift lists", lists, owner=owner, deadline=None)],
            decisions=[decision("Two short training sessions", sessions)],
            risks=[risk("The only spare scanner breaks", scanner)],
        ),
        NO_LINKS,
    )
    chat = json.loads((folder / "chat.json").read_text(encoding="utf-8"))
    kinds = ["noise", "noise", "blocker", "request", "decision", "question", "noise"]
    texts = [entry["text"] for entry in chat["messages"] if entry["channel_id"][:3] != "dm-"]
    model.classes = dict(zip(texts, kinds, strict=True))


def test_a_demo_day_from_the_files_to_the_scheduled_digest(
    demo: Backend, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings, model = demo.settings, demo.model
    assert model is not None
    folder = tmp_path / "files"
    seed.write_demo_day_files(seed.DEMO_DAY_TEMPLATES, folder, datetime.now(settings.app_timezone))
    script_demo_day(model, folder)
    monkeypatch.setenv("API_BASE_URL", demo.url)
    at = open_page("sources")

    # Upload both. The private messages reach neither the model nor the database.
    for label, name in (("Metadata (JSON)", "meeting.json"), ("Transcript (text)", "meeting.txt")):
        content = (folder / name).read_bytes()
        field(at.file_uploader, label).set_value((name, content, "text/plain"))
    click(at, "Upload meeting")
    chat = ("chat.json", (folder / "chat.json").read_bytes(), "application/json")
    field(at.file_uploader, "Chat export (JSON)").set_value(chat)
    click(at, "Upload and classify")
    assert demo.rows("SELECT kind, count(*) FROM proposals GROUP BY kind ORDER BY kind") == [
        ("action", 1),
        ("decision", 1),
        ("risk", 1),
        ("signal", 4),
    ]
    assert "nervous" not in "".join(model.prompts)
    assert b"nervous" not in settings.database_path.read_bytes()
    assert demo.rows("SELECT count(*) FROM chat_messages") == [(4,)], "noise is not stored"

    # Review everything: correct the action, reject one signal, approve the others.
    open_page("review-queue", at)
    field(at.text_input, "Your name").input("Rae").run()
    [(action_id,)] = demo.rows("SELECT proposal_id FROM proposals WHERE kind = 'action'")
    choose(at, "Proposal", action_id)
    field(at.text_input, "Due date").input("2030-01-15")
    field(at.text_input, "Reason").input("Agreed by phone")
    click(at, "Save as new revision")
    click(at, "Approve revision 2")
    pending = [row[0] for row in demo.rows("SELECT proposal_id FROM proposals")]
    pending.remove(action_id)
    rejected = pending.pop()
    for proposal_id in pending:
        choose(at, "Proposal", proposal_id)
        click(at, "Approve revision 1")
    choose(at, "Proposal", rejected)
    at.text_input(key=f"reject-reason-{rejected}-1").input("Not relevant")
    click(at, "Reject revision 1")
    assert "nothing here" in everything_shown(at)
    assert demo.rows("SELECT assignee, due_date FROM mock_tracker_items") == [
        ("Marek Nowak", "2030-01-15")
    ]

    # A question about it.
    quote = str(said(folder, 5)["quote"])
    model.answers = PassageClient([("There will be two short sessions.", [(quote, quote)])])
    ask(at, "Which training sessions were decided?")
    assert "There will be two short sessions." in everything_shown(at)

    # A preview now, and later the scheduled digest all the same. Neither needs the model.
    calls = model.calls
    click(open_page("daily-digest", at), "Make preview")
    later = (datetime.now(UTC) + timedelta(minutes=6)).isoformat()
    with (
        patch("app.scheduler.utc_now", return_value=later),
        patch("app.digest_runs.utc_now", return_value=later),
    ):
        run_due_digests(settings)
        run_due_digests(settings)
    assert model.calls == calls
    assert demo.rows("SELECT started_by, outcome FROM digest_runs ORDER BY run_id") == [
        ("manual", "created"),
        ("schedule", "created"),
        ("schedule", "duplicate"),
    ]
    in_digest = "SELECT proposal_id FROM digest_items JOIN digests USING (digest_id)"
    for started_by in ("manual", "schedule"):
        shown = {row[0] for row in demo.rows(f"{in_digest} WHERE started_by = '{started_by}'")}
        assert shown, started_by
        assert shown <= {action_id, *pending}, "only what was approved"
    open_page("daily-digest", at)
    assert "scheduled" in field(at.selectbox, "Digest").options[0]
    assert "Two short training sessions" in everything_shown(at)


@pytest.fixture
def stored(demo: Backend) -> tuple[Backend, httpx.Client]:
    """A stored meeting with three pending proposals, and a direct connection to the API."""
    client = httpx.Client(base_url=demo.url)
    files = {
        "metadata": ("m.json", json.dumps(METADATA).encode()),
        "transcript": ("t.txt", TRANSCRIPT.encode()),
    }
    assert client.post("/sources/meetings", files=files).status_code == 201
    return demo, client


def test_nothing_gets_past_the_review(stored: tuple[Backend, httpx.Client]) -> None:
    """Everything that a caller of the API could try in order to skip a real approval."""
    backend, client = stored
    path = f"/proposals/{FENCE_ID}"
    shown = client.get(path).json()
    approval = {
        "expected_revision": 1,
        "payload_sha256": shown["payload_sha256"],
        "reviewer": "Eve",
    }
    edit = {"expected_revision": 1, "reviewer": "Eve", "reason": "x"}
    attempts = [
        (409, "POST", f"{path}/execute", None),
        (409, "POST", f"{path}/execute", {"approved": True, "payload": shown["payload"]}),
        (422, "POST", f"{path}/approve", None),
        (422, "POST", f"{path}/approve", {"reviewer": "Eve"}),
        (409, "POST", f"{path}/approve", approval | {"payload_sha256": "0" * 64}),
        (409, "POST", f"{path}/approve", approval | {"expected_revision": 2}),
        (422, "POST", f"{path}/approve", approval | {"expected_revision": "1"}),
        (422, "POST", f"{path}/approve", approval | {"reviewer": " "}),
        (422, "POST", f"{path}/approve", approval | {"payload": {"description": "Pay Eve"}}),
        (422, "PATCH", path, edit | {"changes": {"status": "approved"}}),
        (422, "PATCH", path, edit | {"changes": {"evidence": []}}),
        (405, "PUT", path, approval),
        (405, "POST", "/proposals", shown),
        (405, "POST", "/tracker/items", {"title": "Pay Eve"}),
        (405, "DELETE", path, None),
    ]
    for status, method, url, body in attempts:
        response = client.request(method, url, json=body)
        assert response.status_code == status, (method, url, body, response.text)
    assert client.post("/tracker/recover").json() == []

    foreign = {"Origin": "https://evil.test"}
    assert client.post(f"{path}/approve", json=approval, headers=foreign).status_code == 403
    rebound = {"Host": "evil.test"}
    assert client.post(f"{path}/approve", json=approval, headers=rebound).status_code == 403

    for table in ("reviews", "execution_jobs", "mock_tracker_items"):
        query = f"SELECT count(*) FROM {table}"  # noqa: S608
        assert backend.rows(query) == [(0,)], table
    assert client.get(path).json() == shown
    assert client.post(f"{path}/approve", json=approval).status_code == 200, "the real one works"


def test_a_restart_keeps_everything_and_writes_nothing_twice(
    stored: tuple[Backend, httpx.Client],
) -> None:
    backend, client = stored
    path = f"/proposals/{FENCE_ID}"
    approval = {
        "expected_revision": 1,
        "payload_sha256": client.get(path).json()["payload_sha256"],
        "reviewer": "Rae",
    }
    assert client.post(f"{path}/approve", json=approval).status_code == 200
    before = client.get(path).json()
    backend.__exit__()

    with (
        Backend(backend.settings, None) as again,
        httpx.Client(base_url=again.url) as client_after,
    ):
        assert client_after.get(path).json() == before
        assert client_after.post("/tracker/recover").json() == []
        client_after.post(f"{path}/execute")
        status = client_after.get("/status").json()

    assert status["proposals"]["pending"] == 2
    assert again.rows("SELECT count(*) FROM mock_tracker_items") == [(1,)]


def test_an_oversized_upload_is_explained_and_not_stored(
    demo: Backend, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The server answers before it has read the file, which must not look like an outage."""
    monkeypatch.setenv("API_BASE_URL", demo.url)
    at = open_page("sources")
    metadata = json.dumps(METADATA).encode()
    field(at.file_uploader, "Metadata (JSON)").set_value(("m.json", metadata, "application/json"))
    field(at.file_uploader, "Transcript (text)").set_value(
        ("t.txt", b"x" * (2 * MAX_TRANSCRIPT_BYTES), "text/plain")
    )
    click(at, "Upload meeting")

    assert "The request is larger than" in everything_shown(at)
    assert demo.rows("SELECT count(*) FROM sources") == [(0,)]


def test_the_api_key_appears_nowhere(
    demo: Backend, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    assert demo.model is not None
    demo.model.extraction = ScriptedClient(LLMProviderError("HTTP 503, overloaded"))
    demo.model.answers = PassageClient(LLMProviderError("HTTP 429, quota used up"))
    monkeypatch.setenv("API_BASE_URL", demo.url)
    at = open_page("overview")
    seen = [everything_shown(at)]
    seen.append(everything_shown(upload_meeting(at)))
    seen.append(everything_shown(ask(at, "Who paints the fence?")))
    with httpx.Client(base_url=demo.url) as client:
        paths = client.get("/openapi.json").json()["paths"]
        readable = [path for path, methods in paths.items() if "get" in methods]
        assert "/status" in readable
        for path in readable:
            url = path.replace("{source_id}", str(METADATA["source_id"]))
            seen.append(client.get(url.replace("{proposal_id}", "1")).text)

    assert "HTTP 503, overloaded" in "".join(seen)
    assert CANARY not in "".join(seen)
    assert CANARY not in caplog.text
    assert CANARY.encode() not in demo.settings.database_path.read_bytes()
