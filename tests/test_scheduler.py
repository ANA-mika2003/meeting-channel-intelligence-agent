"""Making digests on schedule and by hand: same service, stored once, every attempt logged."""

import re
import sqlite3
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from threading import Barrier, Event
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from app import digest_runs, scheduler
from app.approval import IntegrityError, edit_proposal, reject
from app.config import Settings, load_settings
from app.db import connect, initialize_database, transaction
from app.digest import Window
from app.digest_runs import (
    ChannelNotFoundError,
    InvalidRunTimeError,
    generate_digest,
    get_digest,
    list_channels,
    list_digests,
    list_runs,
    render_markdown,
)
from app.main import create_app
from app.proposals import get_proposal
from app.schemas import DigestOutcome
from tests.api_client import TestClient
from tests.test_approval import edit, rejection_of, tamper
from tests.test_digest import (
    DAY,
    DECISION_ID,
    FENCE_ID,
    IN_TIME,
    RISK_ID,
    add_meeting,
    add_messages,
    approve_at,
    shown,
)
from tests.test_proposals import rows

SLOT = datetime.fromisoformat(f"{DAY}T18:30:00+00:00")
CLOCK = datetime(2026, 3, 4, 18, 30, 5, tzinfo=UTC)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    """London time, digest at 18:30, and a channel with approved records of a meeting."""
    environ = {
        "DATABASE_PATH": str(tmp_path / "scheduler.db"),
        "APP_TIMEZONE": "Europe/London",
        "DIGEST_TIME": "18:30",
    }
    settings = load_settings(environ=environ, env_file=None)
    initialize_database(settings.database_path)
    add_meeting(settings.database_path)
    approve_at(settings.database_path, IN_TIME)
    return settings


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings)) as client:
        yield client


@pytest.fixture
def at_slot() -> Iterator[None]:
    """The clock of the digest service and the scheduler shows five seconds after the slot."""
    with (
        patch("app.digest_runs.utc_now", return_value=CLOCK.isoformat()),
        patch("app.scheduler.utc_now", return_value=CLOCK.isoformat()),
    ):
        yield


def outcomes(path: Path) -> list[tuple[str, str, str]]:
    log = list_runs(path, 200, 10**9).items
    return [(run.started_by, run.channel_id, run.outcome) for run in reversed(log)]


# --- Service --------------------------------------------------------------------------------------


def test_a_digest_is_stored_and_read_back_unchanged(settings: Settings) -> None:
    path = settings.database_path

    digest, is_new = generate_digest(path, settings, "beds", SLOT)

    assert is_new
    assert (digest.local_date, digest.slot) == (DAY, "18:30:00+00:00")
    assert (digest.starts_at, digest.cutoff) == (f"{DAY}T00:00:00+00:00", SLOT.isoformat())
    assert len(shown(digest.content)) == 4
    assert get_digest(path, digest.digest_id) == digest
    assert get_digest(path, 99) is None


def test_the_same_slot_gives_the_stored_digest(settings: Settings) -> None:
    path = settings.database_path
    first, _ = generate_digest(path, settings, "beds", SLOT)
    # Later changes do not alter a digest that was already made.
    edit_proposal(path, FENCE_ID, edit(owner="Ana Lima"))

    # The same instant, written with another offset and a fraction of a second.
    same = datetime.fromisoformat("2026-03-05T00:00:00.700000+05:30")
    second, is_new = generate_digest(path, settings, "beds", same)

    assert (second, is_new) == (first, False)
    assert len(list_digests(path, 50, 10**9).items) == 1
    assert outcomes(path) == [("manual", "beds", "created"), ("manual", "beds", "duplicate")]


def test_another_time_gives_another_digest(settings: Settings) -> None:
    path = settings.database_path
    early, _ = generate_digest(path, settings, "beds", SLOT - timedelta(hours=1))
    late, is_new = generate_digest(path, settings, "beds", SLOT)

    assert is_new
    assert (len(shown(early.content)), len(shown(late.content))) == (0, 4)


def test_an_hour_that_happens_twice_has_two_slots(settings: Settings) -> None:
    first = datetime.fromisoformat("2025-10-26T00:30:00+00:00")  # 01:30 summer time
    slots = [
        generate_digest(settings.database_path, settings, "beds", moment)[0].slot
        for moment in (first, first + timedelta(hours=1))
    ]

    assert slots == ["01:30:00+01:00", "01:30:00+00:00"]


def test_simultaneous_runs_make_one_digest(settings: Settings) -> None:
    path, workers = settings.database_path, 8
    barrier = Barrier(workers)

    def run(_: int) -> tuple[int, bool]:
        barrier.wait()
        digest, is_new = generate_digest(path, settings, "beds", SLOT)
        return digest.digest_id, is_new

    with ThreadPoolExecutor(workers) as pool:
        results = list(pool.map(run, range(workers)))

    assert sorted(is_new for _, is_new in results) == [False] * (workers - 1) + [True]
    assert len({digest_id for digest_id, _ in results}) == 1
    assert rows(path, "SELECT count(*) FROM digests")[0][0] == 1
    assert rows(path, "SELECT count(*) FROM digest_items")[0][0] == 4
    assert [o for *_, o in outcomes(path)].count("duplicate") == workers - 1


def test_a_failed_digest_leaves_only_its_reason(settings: Settings) -> None:
    path = settings.database_path
    tamper(path, "segments_no_update", "UPDATE segments SET text = 'Changed'")

    with pytest.raises(IntegrityError):
        generate_digest(path, settings, "beds", SLOT)

    assert list_digests(path, 50, 10**9).items == []
    [run] = list_runs(path, 50, 10**9).items
    assert (run.outcome, run.digest_id) == (DigestOutcome.FAILED, None)
    assert run.reason
    assert "Changed" not in run.reason


def test_an_error_while_storing_leaves_no_partial_digest(settings: Settings) -> None:
    path = settings.database_path
    with connect(path) as connection:
        connection.execute(
            "CREATE TRIGGER disk_is_full BEFORE INSERT ON digest_items WHEN NEW.position = 2"
            " BEGIN SELECT RAISE(ABORT, 'disk is full'); END"
        )

    with pytest.raises(sqlite3.IntegrityError):
        generate_digest(path, settings, "beds", SLOT)

    assert rows(path, "SELECT * FROM digests") == []
    assert rows(path, "SELECT * FROM digest_items") == []
    assert outcomes(path) == [("manual", "beds", "failed")]


def test_unusable_requests_are_refused(settings: Settings) -> None:
    path = settings.database_path

    with pytest.raises(ChannelNotFoundError):
        generate_digest(path, settings, "unknown", SLOT)
    with pytest.raises(InvalidRunTimeError, match="not come yet"):
        generate_digest(path, settings, "beds", datetime.now(UTC) + timedelta(minutes=1))
    with pytest.raises(InvalidRunTimeError, match="offset"):
        generate_digest(path, settings, "beds", datetime(2026, 3, 4, 18, 30))

    assert outcomes(path) == []


def test_an_empty_digest_is_stored_and_says_so(settings: Settings) -> None:
    digest, _ = generate_digest(settings.database_path, settings, "beds", SLOT + timedelta(days=1))

    assert shown(digest.content) == []
    assert digest.notes == ["No approved record of this channel and day existed at the cutoff."]
    assert render_markdown(digest).count("Nothing.") == 3


def test_a_short_digest_says_so(settings: Settings) -> None:
    digest, _ = generate_digest(settings.database_path, settings, "beds", SLOT)

    assert digest.notes == ["This digest has 3/1/0 items instead of 3/2/1. Nothing was added."]


def test_a_stored_digest_is_hidden_when_consent_is_gone(
    settings: Settings, client: TestClient
) -> None:
    digest, _ = generate_digest(settings.database_path, settings, "beds", SLOT)
    tamper(settings.database_path, "sources_no_update", "UPDATE sources SET consent = 0")

    for path in ("", "/markdown"):
        response = client.get(f"/digests/{digest.digest_id}{path}")
        assert response.status_code == 403
        assert "fence" not in response.text


# --- Database -------------------------------------------------------------------------------------

ITEM = "INSERT INTO digest_items VALUES (1, ?, ?, ?, ?, ?)"
CITED = '{"evidence": [1]}'


@pytest.mark.parametrize(
    ("values", "message"),
    [
        (("moved", 1, 5, 1, CITED), "approved by its cutoff"),  # pending
        (("needs_attention", 1, RISK_ID, 1, CITED), "approved by its cutoff"),  # then rejected
        (("moved", 1, FENCE_ID, 1, CITED), "approved by its cutoff"),  # edited, so not approved
        (("moved", 1, FENCE_ID, 2, CITED), "approved by its cutoff"),
        (("moved", 1, 6, 1, CITED), "approved by its cutoff"),  # approved after the cutoff
        (("moved", 1, DECISION_ID, 1, '{"evidence": []}'), "CHECK"),
        (("moved", 1, DECISION_ID, 1, "{}"), "CHECK"),
        (("moved", 4, DECISION_ID, 1, CITED), "CHECK"),
        (("to_decide", 2, DECISION_ID, 1, CITED), "CHECK"),
    ],
)
def test_the_database_refuses_items_that_do_not_belong_in_a_digest(
    settings: Settings, values: tuple[Any, ...], message: str
) -> None:
    path = settings.database_path
    add_messages(path, ("question", "Which seeds?"), ("question", "Which tools?"))
    approve_at(path, f"{DAY}T18:30:01+00:00", 6)
    edit_proposal(path, FENCE_ID, edit(owner="Ana Lima"))
    reject(path, RISK_ID, rejection_of(get_proposal(path, RISK_ID)))
    generate_digest(path, settings, "beds", SLOT - timedelta(hours=2))  # an empty one, for its row
    insert = "INSERT INTO digests SELECT 2, channel_id, channel_name, local_date, 'x', timezone,"
    with connect(path) as connection:
        connection.execute(
            f"{insert} starts_at, ?, started_by, created_at, left_out_json FROM digests",
            (SLOT.isoformat(),),
        )
        item = ITEM.replace("(1,", "(2,")
        with pytest.raises(sqlite3.IntegrityError, match=message):
            connection.execute(item, values)
        connection.execute(item, ("moved", 1, DECISION_ID, 1, CITED))  # this one is fine


def test_the_database_refuses_a_second_digest_for_a_slot(settings: Settings) -> None:
    generate_digest(settings.database_path, settings, "beds", SLOT)
    copy = (
        "INSERT INTO digests (channel_id, channel_name, local_date, slot, timezone, starts_at,"
        " cutoff, started_by, created_at, left_out_json) SELECT channel_id, channel_name,"
        " local_date, slot, timezone, starts_at, cutoff, started_by, created_at, left_out_json"
        " FROM digests"
    )

    with (
        connect(settings.database_path) as connection,
        pytest.raises(sqlite3.IntegrityError, match="UNIQUE"),
    ):
        connection.execute(copy)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE digests SET slot = 'x'",
        "DELETE FROM digests",
        "UPDATE digest_items SET item_json = '{}'",
        "DELETE FROM digest_items",
        "UPDATE digest_runs SET outcome = 'created'",
        "DELETE FROM digest_runs",
    ],
)
def test_digests_and_their_log_are_immutable(settings: Settings, statement: str) -> None:
    generate_digest(settings.database_path, settings, "beds", SLOT)

    with (
        connect(settings.database_path) as connection,
        pytest.raises(sqlite3.IntegrityError, match="cannot be"),
        transaction(connection),
    ):
        connection.execute(statement)


# --- Scheduler ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("timezone", "after", "expected"),
    [
        ("Asia/Kolkata", "2026-03-04T12:59:00+00:00", "2026-03-04T13:00:00+00:00"),
        ("Asia/Kolkata", "2026-03-04T13:00:01+00:00", "2026-03-05T13:00:00+00:00"),
        # The wall clock counts, so in summer the job runs an hour earlier in UTC.
        ("Europe/London", "2026-03-28T19:00:00+00:00", "2026-03-29T17:30:00+00:00"),
    ],
)
def test_the_job_is_due_at_the_configured_local_time(
    settings: Settings, timezone: str, after: str, expected: str
) -> None:
    changed = settings.model_copy(update={"app_timezone": ZoneInfo(timezone)})
    [job] = scheduler.create_scheduler(changed).get_jobs()

    due = job.trigger.get_next_fire_time(None, datetime.fromisoformat(after))

    assert due.astimezone(UTC).isoformat() == expected


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ("2026-03-04T18:30:00+00:00", "2026-03-04T18:30:00+00:00"),
        ("2026-03-04T18:29:59+00:00", "2026-03-03T18:30:00+00:00"),
        ("2026-03-05T00:10:00+00:00", "2026-03-04T18:30:00+00:00"),  # a job that started late
    ],
)
def test_a_late_job_uses_the_time_it_was_due(settings: Settings, now: str, expected: str) -> None:
    slot = scheduler.latest_slot(datetime.fromisoformat(now), settings)

    assert slot.isoformat() == expected


def test_the_scheduler_itself_triggers_the_digests(settings: Settings, at_slot: None) -> None:
    """The real scheduler thread runs the real job. Only its due time is moved to now."""
    done = Event()
    running = scheduler.create_scheduler(settings)
    running.add_listener(lambda _: done.set(), scheduler_events())
    running.start()
    try:
        running.modify_job(scheduler.JOB_ID, next_run_time=datetime.now(UTC))
        assert done.wait(10)
    finally:
        running.shutdown()

    [digest] = list_digests(settings.database_path, 50, 10**9).items
    assert (digest.started_by, digest.local_date) == ("schedule", DAY)
    assert digest.cutoff == SLOT.isoformat(), "the slot, not the moment when the job ran"
    assert outcomes(settings.database_path) == [("schedule", "beds", "created")]


def scheduler_events() -> int:
    from apscheduler.events import EVENT_JOB_ERROR, EVENT_JOB_EXECUTED

    return EVENT_JOB_EXECUTED | EVENT_JOB_ERROR


def test_scheduled_and_manual_runs_give_the_same_digest(
    settings: Settings, tmp_path: Path, at_slot: None
) -> None:
    twin = settings.model_copy(update={"database_path": tmp_path / "twin.db"})
    with connect(settings.database_path) as connection:
        connection.execute("VACUUM INTO ?", (str(twin.database_path),))

    scheduler.run_due_digests(settings)
    manual, _ = generate_digest(twin.database_path, twin, "beds", SLOT)
    scheduled = get_digest(settings.database_path, 1)

    assert scheduled is not None
    assert scheduled.model_copy(update={"started_by": "manual"}) == manual
    # The other way of running it finds the digest that exists.
    assert generate_digest(settings.database_path, settings, "beds", SLOT) == (scheduled, False)


def test_a_manual_preview_does_not_replace_the_scheduled_digest(
    settings: Settings, at_slot: None
) -> None:
    path = settings.database_path
    preview, _ = generate_digest(path, settings, "beds", SLOT)
    edit_proposal(path, FENCE_ID, edit(owner="Ana Lima"))  # before the scheduler comes to it

    scheduler.run_due_digests(settings)
    scheduler.run_due_digests(settings)

    assert outcomes(path)[1:] == [
        ("schedule", "beds", "created"),
        ("schedule", "beds", "duplicate"),
    ]
    scheduled, is_new = generate_digest(path, settings, "beds", SLOT)
    assert (scheduled.started_by, is_new) == ("schedule", False), "the scheduled one counts"
    assert (len(shown(preview.content)), len(shown(scheduled.content))) == (4, 3)
    assert get_digest(path, preview.digest_id) == preview


def test_one_failing_channel_does_not_stop_the_others(settings: Settings, at_slot: None) -> None:
    path = settings.database_path
    add_messages(path, ("question", "Which seeds?"))
    tamper(path, "segments_no_update", "UPDATE segments SET text = 'Changed'")

    assert list_channels(path) == ["beds", "tools"]
    scheduler.run_due_digests(settings)

    assert outcomes(path) == [("schedule", "beds", "failed"), ("schedule", "tools", "created")]


def test_the_application_starts_and_stops_the_scheduler(settings: Settings) -> None:
    created = []

    def create(settings: Settings) -> Any:
        created.append(scheduler.create_scheduler(settings))
        return created[-1]

    with patch("app.main.create_scheduler", side_effect=create):
        app = create_app(settings)
        assert created == [], "building the application starts nothing"
        with TestClient(app):
            [running] = created
            assert running.running
            assert [job.id for job in running.get_jobs()] == [scheduler.JOB_ID]
        assert not running.running


# --- API ------------------------------------------------------------------------------------------


def test_digests_over_http(client: TestClient) -> None:
    request = {"channel_id": "beds", "run_at": f"{DAY}T18:30:00+00:00"}
    created, repeated = (client.post("/digests", json=request) for _ in range(2))

    assert (created.status_code, repeated.status_code) == (201, 200)
    assert created.json() == repeated.json()
    digest_id = created.json()["digest_id"]
    assert client.get(f"/digests/{digest_id}").json() == created.json()
    [summary] = client.get("/digests", params={"channel_id": "beds"}).json()["items"]
    assert summary["cutoff"] == request["run_at"]
    assert "content" not in summary
    assert client.get("/digests", params={"channel_id": "tools"}).json()["items"] == []
    runs = client.get("/digest-runs").json()["items"]
    assert [run["outcome"] for run in runs] == ["duplicate", "created"]


def test_without_a_time_the_digest_is_made_as_of_now(client: TestClient) -> None:
    before = datetime.now(UTC) - timedelta(seconds=1)

    digest = client.post("/digests", json={"channel_id": "beds"}).json()

    assert before <= datetime.fromisoformat(digest["cutoff"]) <= datetime.now(UTC)
    assert digest["content"]["moved"] == []


@pytest.mark.parametrize(
    ("body", "status"),
    [
        ({"channel_id": "unknown"}, 404),
        ({"channel_id": "beds", "run_at": "2026-03-04T18:30:00"}, 422),
        ({"channel_id": "beds", "run_at": "2999-01-01T00:00:00Z"}, 422),
        ({"channel_id": "beds", "run_at": "0001-01-01T00:00:00Z"}, 422),
        ({"channel_id": "beds", "run_at": 1772649000}, 422),
        ({"channel_id": "beds", "approved_by": "me"}, 422),
        ({}, 422),
    ],
)
def test_bad_requests_are_refused(client: TestClient, body: dict[str, Any], status: int) -> None:
    assert client.post("/digests", json=body).status_code == status
    assert client.get("/digests").json()["items"] == []


def test_unknown_digests_are_not_found(client: TestClient) -> None:
    assert client.get("/digests/7").status_code == 404
    assert client.get("/digests/7/markdown").status_code == 404


def test_the_file_cites_a_source_for_every_line(client: TestClient) -> None:
    request = {"channel_id": "beds", "run_at": SLOT.isoformat()}
    digest_id = client.post("/digests", json=request).json()["digest_id"]

    response = client.get(f"/digests/{digest_id}/markdown")

    assert response.headers["content-type"].startswith("text/markdown")
    assert f'filename="digest-beds-{DAY}-{digest_id}.md"' in response.headers["content-disposition"]
    lines = response.text.splitlines()
    items = [n for n, line in enumerate(lines) if re.match(r"\d\. ", line)]
    assert len(items) == 4
    assert all(lines[n + 1].startswith("   - Source: ") for n in items)


def test_source_text_cannot_change_the_file(settings: Settings) -> None:
    text = "Which [seeds](http://evil.test)?\n\n## Decided\n1. <b>Pay</b> `now` ![x](y)"
    add_messages(settings.database_path, ("question", text))
    approve_at(settings.database_path, IN_TIME, 5)

    digest, _ = generate_digest(settings.database_path, settings, "beds", SLOT)
    lines = render_markdown(digest).splitlines()

    assert [line for line in lines if line.startswith("#")] == [
        f"# Daily digest: beds, {DAY}",
        "## Things that moved",
        "## Needs attention",
        "## To decide",
        "## Notes",
    ]
    [question] = [line for line in lines if "Open question" in line]
    assert r"\[seeds\]\(http://evil.test\)" in question
    assert r"\<b\>Pay" in question


def test_no_model_is_involved(settings: Settings, client: TestClient) -> None:
    with patch("app.main.create_llm_client", side_effect=AssertionError("a model was used")):
        response = client.post("/digests", json={"channel_id": "beds", "run_at": SLOT.isoformat()})
        scheduler.run_due_digests(settings)

    assert response.status_code == 201
    imported = {name for module in (digest_runs, scheduler) for name in vars(module)}
    assert not {"LLMClient", "create_llm_client", "adapters"} & imported


def test_windows_of_a_day_share_their_start() -> None:
    london = ZoneInfo("Europe/London")
    starts = {Window.until(SLOT - timedelta(hours=n), london).start for n in range(18)}

    assert starts == {datetime(2026, 3, 4, tzinfo=london)}
