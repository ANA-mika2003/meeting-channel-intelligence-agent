"""Tracker writes: only approved actions, exactly once, and every attempt is logged.

These tests use the real services and the real mock tracker in a database file.
"""

import json
import sqlite3
import subprocess
import sys
import threading
from collections import Counter
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

import seed
from app import tracker
from app.adapters import MockTracker, TrackerError, TrackerWrite
from app.approval import ProposalNotFoundError, ReviewConflictError, approve, edit_proposal, reject
from app.config import PROJECT_ROOT
from app.db import connect
from app.main import create_app
from app.proposals import ProcessingError, get_proposal, process_source
from app.schemas import NewTrackerItem, WriteOutcome
from app.tracker import (
    ExecutionBlockedError,
    approve_and_execute,
    execute,
    list_items,
    list_write_attempts,
    recover,
)
from tests.api_client import TestClient
from tests.test_approval import (
    COMPOST_ID,
    DECISION_ID,
    FENCE_ID,
    RISK_ID,
    approval_of,
    approve_current,
    edit,
    rejection_of,
    reviewable,  # noqa: F401 (fixture)
    tamper,
)
from tests.test_extraction import ScriptedClient, answer
from tests.test_grounding import COMPOST, FENCE, LINES, action, quote
from tests.test_proposals import GARDEN, SETTINGS, database, make_client, rows  # noqa: F401

LADDER = action("Bring the ladder", quote(4))


def approve_and_write(path: Path, proposal_id: int) -> tracker.ApprovalResult:
    return approve_and_execute(
        path, proposal_id, approval_of(get_proposal(path, proposal_id)), SETTINGS
    )


def outcomes(path: Path) -> list[str]:
    """The write log, oldest first."""
    return [a.outcome.value for a in reversed(list_write_attempts(path, 200, 10**9).items)]


def item_count(path: Path) -> int:
    return len(list_items(path, SETTINGS, 200).items)


class BrokenTracker(MockTracker):
    """Writes the item, then reports a failure."""

    def create_item(self, item: NewTrackerItem, idempotency_key: str) -> TrackerWrite:
        super().create_item(item, idempotency_key)
        raise TrackerError("the tracker answered HTTP 503")


@pytest.fixture
def broken(monkeypatch: pytest.MonkeyPatch) -> Iterator[pytest.MonkeyPatch]:
    """The tracker fails until the test calls ``broken.undo()``."""
    with monkeypatch.context() as patch:
        patch.setattr(tracker, "create_tracker", lambda _, connection: BrokenTracker(connection))
        yield patch


# --- Exactly once -----------------------------------------------------------------------------


def test_three_approved_actions_and_two_reruns_give_three_items_and_nine_attempts(
    database: Path,  # noqa: F811
) -> None:
    script = answer(actions=[FENCE, COMPOST, LADDER])
    process_source(database, GARDEN, ScriptedClient(script), SETTINGS)
    proposal_ids = [number for (number,) in rows(database, "SELECT proposal_id FROM proposals")]
    assert len(proposal_ids) == 3

    for proposal_id in proposal_ids:
        assert approve_and_write(database, proposal_id).execution.outcome == "created"
    for _ in range(2):
        for proposal_id in proposal_ids:
            assert execute(database, proposal_id, SETTINGS).outcome == "deduplicated"

    assert item_count(database) == 3
    assert Counter(outcomes(database)) == {"created": 3, "deduplicated": 6}
    linked = rows(database, "SELECT DISTINCT proposal_id, tracker_item_id FROM write_attempts")
    assert len(linked) == 3, "every attempt names the one item of its proposal"


def test_the_item_carries_the_source_the_quote_and_the_reviewed_values(
    reviewable: Path,  # noqa: F811
) -> None:
    edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill", due_date="UNSPECIFIED"))
    result = approve_and_write(reviewable, FENCE_ID)

    [item] = list_items(reviewable, SETTINGS, 10).items
    assert result.execution.tracker_item_id == item.item_id
    assert result.proposal.execution_status == "succeeded"
    assert (item.title, item.assignee, item.due_date) == ("Paint the fence", "Dan Hill", None)
    for expected in (
        "Owner: Dan Hill (set by a reviewer, not taken from the source)",
        "Due date: UNSPECIFIED (set by a reviewer, not taken from the source)",
        "Open question: By what date",
        f'Quote: "{LINES[2][1]}"',
        "Speaker: Ana Lima",
        f"Source: {GARDEN}, segment {GARDEN}:00003, at 00:00:03",
        "Approved by Rae (self-declared) at ",
        f"revision 2, payload SHA-256 {result.proposal.payload_sha256}",
    ):
        assert expected in item.description


# --- Refusals -----------------------------------------------------------------------------------


def test_only_approved_actions_are_written(reviewable: Path) -> None:  # noqa: F811
    reject(reviewable, COMPOST_ID, rejection_of(get_proposal(reviewable, COMPOST_ID)))
    assert approve_and_write(reviewable, DECISION_ID).execution is None
    approve_current(reviewable, RISK_ID)

    reasons = {}
    for proposal_id in (FENCE_ID, COMPOST_ID, DECISION_ID, RISK_ID):
        with pytest.raises(ExecutionBlockedError) as error:
            execute(reviewable, proposal_id, SETTINGS)
        reasons[proposal_id] = str(error.value)
    with pytest.raises(ProposalNotFoundError):
        execute(reviewable, 99, SETTINGS)

    assert reasons == {
        FENCE_ID: "the proposal is pending, not approved",
        COMPOST_ID: "the proposal is rejected, not approved",
        DECISION_ID: "only actions are written to the tracker",
        RISK_ID: "only actions are written to the tracker",
    }
    assert item_count(reviewable) == 0
    assert outcomes(reviewable) == ["blocked"] * 5, "refusals are logged too"


@pytest.mark.parametrize(
    ("trigger", "statement"),
    [
        # A forged status without any approval
        ("proposals_need_a_review", "UPDATE proposals SET status = 'approved'"),
        ("sources_no_update", "UPDATE sources SET consent = 0"),
        ("evidence_no_update", "UPDATE proposal_evidence SET quote = 'he agreed'"),
        ("segments_no_update", "UPDATE segments SET text = 'Nothing was said'"),
        (
            "revisions_no_update",
            "UPDATE proposal_revisions SET payload_json = replace(payload_json, 'Dan Fox', 'Eve')",
        ),
        ("reviews_no_update", "UPDATE reviews SET decision = 'rejected', reason = 'x'"),
        ("reviews_no_update", "UPDATE reviews SET payload_sha256 = 'other'"),
        ("jobs_facts_no_update", "UPDATE execution_jobs SET status = 'cancelled'"),
    ],
)
def test_execution_checks_everything_again(
    reviewable: Path,  # noqa: F811
    trigger: str,
    statement: str,
) -> None:
    if trigger != "proposals_need_a_review":
        approve_current(reviewable, FENCE_ID)
    tamper(reviewable, trigger, statement)

    with pytest.raises(ExecutionBlockedError):
        execute(reviewable, FENCE_ID, SETTINGS)

    assert item_count(reviewable) == 0
    assert outcomes(reviewable) == ["blocked"]


def test_a_payload_and_hash_changed_together_still_differ_from_the_approval(
    reviewable: Path,  # noqa: F811
) -> None:
    approve_current(reviewable, FENCE_ID)
    tamper(
        reviewable,
        "revisions_no_update",
        "UPDATE proposal_revisions SET (payload_json, payload_sha256) = (SELECT payload_json,"
        " payload_sha256 FROM proposal_revisions WHERE proposal_id = 1)",
    )

    with pytest.raises(ExecutionBlockedError, match="not the one that was approved"):
        execute(reviewable, FENCE_ID, SETTINGS)


def test_an_approval_does_not_cover_a_later_revision_with_the_same_content(
    reviewable: Path,  # noqa: F811
) -> None:
    approve_current(reviewable, FENCE_ID)
    with connect(reviewable) as connection:
        connection.execute(
            "INSERT INTO proposal_revisions SELECT proposal_id, 2, payload_json, payload_sha256,"
            " created_at, 'Eve', 'x', '[]' FROM proposal_revisions WHERE proposal_id = 2"
        )
    tamper(
        reviewable,
        "proposals_need_a_review proposals_with_a_job_no_update",
        "UPDATE proposals SET current_revision = 2 WHERE proposal_id = 2",
    )

    with pytest.raises(ExecutionBlockedError, match="does not cover the current revision"):
        execute(reviewable, FENCE_ID, SETTINGS)


def test_an_obsolete_job_is_never_executed(reviewable: Path) -> None:  # noqa: F811
    approve_current(reviewable, FENCE_ID)
    edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill"))

    assert recover(reviewable, SETTINGS, 10) == []
    with pytest.raises(ExecutionBlockedError, match="pending"):
        execute(reviewable, FENCE_ID, SETTINGS)

    approve_and_write(reviewable, FENCE_ID)
    assert [item.assignee for item in list_items(reviewable, SETTINGS, 10).items] == ["Dan Hill"]


def test_after_execution_nothing_can_change_any_more(reviewable: Path) -> None:  # noqa: F811
    done = approve_and_write(reviewable, FENCE_ID).proposal

    with pytest.raises(ReviewConflictError, match="tracker item exists"):
        edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill"))
    with pytest.raises(ReviewConflictError, match="tracker item exists"):
        reject(reviewable, FENCE_ID, rejection_of(done))
    with connect(reviewable) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute("UPDATE execution_jobs SET status = 'queued', tracker_item_id = NULL")

    assert get_proposal(reviewable, FENCE_ID) == done


# --- Failure and recovery -----------------------------------------------------------------------


def test_a_failed_write_keeps_the_approval_and_can_be_repeated(
    reviewable: Path,  # noqa: F811
    broken: pytest.MonkeyPatch,
) -> None:
    result = approve_and_write(reviewable, FENCE_ID)

    assert (result.proposal.status, result.proposal.execution_status) == ("approved", "failed")
    assert result.execution.reason == "the tracker answered HTTP 503"
    assert item_count(reviewable) == 0, "the item was rolled back with the job"

    broken.undo()
    assert execute(reviewable, FENCE_ID, SETTINGS).outcome == "created"
    assert outcomes(reviewable) == ["failed", "created"]
    assert rows(reviewable, "SELECT count(*) FROM reviews") == [(1,)], "no second approval"


def test_an_unexpected_error_is_logged_without_details(
    reviewable: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(*_: object) -> None:
        raise ValueError("private detail")

    monkeypatch.setattr(tracker, "create_tracker", explode)
    with pytest.raises(ValueError, match="private"):
        approve_and_write(reviewable, FENCE_ID)

    [attempt] = list_write_attempts(reviewable, 10, 10**9).items
    assert (attempt.outcome, attempt.reason) == ("failed", "unexpected ValueError")
    assert get_proposal(reviewable, FENCE_ID).execution_status == "failed"


def test_a_crash_before_the_write_is_recovered_once(reviewable: Path) -> None:  # noqa: F811
    approve_current(reviewable, FENCE_ID)  # the process ends here: approved, queued, not written
    approve_current(reviewable, COMPOST_ID)

    recovered = recover(reviewable, SETTINGS, 10)

    assert [attempt.outcome for attempt in recovered] == ["created", "created"]
    assert recover(reviewable, SETTINGS, 10) == []
    assert item_count(reviewable) == 2


KILLED_DURING_THE_WRITE = """
import os, sys
from pathlib import Path
from app import tracker
from app.adapters import MockTracker
from tests.test_proposals import SETTINGS

def die(*_):
    os._exit(9)

MockTracker.create_item = die
tracker.execute(Path(sys.argv[1]), int(sys.argv[2]), SETTINGS)
"""


def test_an_attempt_of_a_killed_process_is_logged(
    reviewable: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    approve_current(reviewable, FENCE_ID)
    command = [sys.executable, "-c", KILLED_DURING_THE_WRITE, str(reviewable), str(FENCE_ID)]
    assert subprocess.run(command, cwd=PROJECT_ROOT, check=False).returncode == 9  # noqa: S603
    assert outcomes(reviewable) == [], "a killed process can log nothing itself"

    assert tracker.log_interrupted(reviewable) == 0, "it could still be running elsewhere"
    monkeypatch.setattr(tracker, "LONGEST_WRITE_SECONDS", -1)
    assert tracker.log_interrupted(reviewable) == 1
    assert tracker.log_interrupted(reviewable) == 0

    [attempt] = list_write_attempts(reviewable, 10, 10**9).items
    assert (attempt.outcome, attempt.proposal_id) == ("failed", FENCE_ID)
    assert attempt.reason.startswith("interrupted")
    assert attempt.job_id is not None
    [recovered] = recover(reviewable, SETTINGS, 10)
    assert (recovered.outcome, item_count(reviewable)) == ("created", 1)


def test_finished_attempts_leave_no_open_entry(
    reviewable: Path,  # noqa: F811
    broken: pytest.MonkeyPatch,
) -> None:
    approve_and_write(reviewable, FENCE_ID)  # fails
    broken.undo()
    execute(reviewable, FENCE_ID, SETTINGS)
    with pytest.raises(ExecutionBlockedError):
        execute(reviewable, RISK_ID, SETTINGS)
    with pytest.raises(ProposalNotFoundError):
        execute(reviewable, 999, SETTINGS)

    assert outcomes(reviewable) == ["failed", "created", "blocked", "blocked"]
    assert rows(reviewable, "SELECT * FROM open_write_attempts") == []


def test_an_item_that_the_tracker_already_has_is_not_created_again(
    reviewable: Path,  # noqa: F811
) -> None:
    """A real tracker can accept an item although the answer never arrives."""
    approve_and_write(reviewable, FENCE_ID)
    tamper(
        reviewable,
        "finished_jobs_no_update",
        "UPDATE execution_jobs SET status = 'failed', tracker_item_id = NULL",
    )

    attempt = execute(reviewable, FENCE_ID, SETTINGS)

    assert (attempt.outcome, attempt.tracker_item_id) == (WriteOutcome.DEDUPLICATED, "MOCK-1")
    assert item_count(reviewable) == 1


def test_an_older_item_with_other_content_is_not_taken_for_the_approved_one(
    reviewable: Path,  # noqa: F811
) -> None:
    """Possible with a real tracker: it stored an item, reported a failure, then came an edit."""
    approve_current(reviewable, FENCE_ID)
    with connect(reviewable) as connection:
        MockTracker(connection).create_item(
            NewTrackerItem(title="Old", description="Old", assignee=None, due_date=None),
            tracker._idempotency_key(connection, FENCE_ID),
        )

    attempt = execute(reviewable, FENCE_ID, SETTINGS)

    assert (attempt.outcome, item_count(reviewable)) == ("failed", 1)
    assert "other content" in attempt.reason


def test_one_blocked_job_does_not_stop_the_recovery_of_others(
    reviewable: Path,  # noqa: F811
) -> None:
    approve_current(reviewable, COMPOST_ID)
    approve_current(reviewable, FENCE_ID)
    tamper(
        reviewable,
        "evidence_no_update",
        "UPDATE proposal_evidence SET quote = 'x9' WHERE proposal_id = 1",
    )

    recovered = recover(reviewable, SETTINGS, 10)

    assert [attempt.outcome for attempt in recovered] == ["blocked", "created"]


# --- Concurrency ------------------------------------------------------------------------------


def run_together(*tasks: Callable[[], object]) -> list[object]:
    """Start all tasks at the same moment. Returns results, or refusals as exceptions."""
    barrier = threading.Barrier(len(tasks))

    def run(task: Callable[[], object]) -> object:
        barrier.wait(10)
        try:
            return task()
        except ProcessingError as error:
            return error

    with ThreadPoolExecutor(len(tasks)) as pool:
        return list(pool.map(run, tasks))


def test_simultaneous_executions_create_one_item(reviewable: Path) -> None:  # noqa: F811
    approve_current(reviewable, FENCE_ID)

    run_together(*[lambda: execute(reviewable, FENCE_ID, SETTINGS)] * 6)

    assert item_count(reviewable) == 1
    assert Counter(outcomes(reviewable)) == {"created": 1, "deduplicated": 5}


@pytest.mark.parametrize("round_number", range(5))
def test_simultaneous_edit_and_execution_have_one_winner(
    reviewable: Path,  # noqa: F811
    round_number: int,
) -> None:
    approve_current(reviewable, FENCE_ID)

    edited, executed = run_together(
        lambda: edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill")),
        lambda: execute(reviewable, FENCE_ID, SETTINGS),
    )

    proposal = get_proposal(reviewable, FENCE_ID)
    if isinstance(edited, ReviewConflictError):
        assert (executed.outcome, proposal.revision, item_count(reviewable)) == ("created", 1, 1)
    else:
        assert isinstance(executed, ExecutionBlockedError)
        assert (proposal.status, proposal.revision, item_count(reviewable)) == ("pending", 2, 0)


@pytest.mark.parametrize("round_number", range(5))
def test_simultaneous_edit_and_approval_have_one_consistent_result(
    reviewable: Path,  # noqa: F811
    round_number: int,
) -> None:
    seen = get_proposal(reviewable, FENCE_ID)

    _, approved = run_together(
        lambda: edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill")),
        lambda: approve(reviewable, FENCE_ID, approval_of(seen)),
    )

    # The edit always succeeds: it either comes first, or invalidates the approval.
    proposal = get_proposal(reviewable, FENCE_ID)
    assert (proposal.status, proposal.revision, proposal.execution_status) == ("pending", 2, None)
    assert len(proposal.reviews) == (0 if isinstance(approved, ReviewConflictError) else 1)


# --- The mock tracker -------------------------------------------------------------------------


def test_the_mock_returns_untidy_items_from_other_people(reviewable: Path) -> None:  # noqa: F811
    assert seed.seed_tracker(reviewable, seed.TRACKER_ITEMS) == 4
    assert seed.seed_tracker(reviewable, seed.TRACKER_ITEMS) == 0

    first = list_items(reviewable, SETTINGS, limit=3)
    rest = list_items(reviewable, SETTINGS, limit=3, after=first.next_cursor)

    items = [*first.items, *rest.items]
    assert (len(items), rest.next_cursor) == (4, None)
    assert {item.assignee for item in items} >= {None, ""}
    assert "end of quarter" in {item.due_date for item in items}


def test_agent_code_never_names_the_mock() -> None:
    for path in (Path(tracker.__file__).parent).glob("*.py"):
        if path.name not in {"adapters.py", "db.py"}:
            assert "mock_tracker_items" not in path.read_text(encoding="utf-8"), path.name
            assert "MockTracker" not in path.read_text(encoding="utf-8"), path.name


# --- HTTP ---------------------------------------------------------------------------------------


@pytest.fixture
def client(reviewable: Path) -> Iterator[TestClient]:  # noqa: F811
    settings = SETTINGS.model_copy(update={"database_path": reviewable})
    with TestClient(create_app(settings), raise_server_exceptions=False) as test_client:
        yield test_client


def decision_body(client: TestClient, proposal_id: int, **changes: object) -> dict:
    seen = client.get(f"/proposals/{proposal_id}").json()
    return {
        "expected_revision": seen["revision"],
        "payload_sha256": seen["payload_sha256"],
        "reviewer": "Rae",
    } | changes


def test_the_whole_review_over_http(client: TestClient) -> None:
    seen = decision_body(client, FENCE_ID)
    change = {
        "expected_revision": 1,
        "reviewer": "Rae",
        "reason": "Confirmed",
        "changes": {"owner": "Dan Hill"},
    }
    edited = client.patch(f"/proposals/{FENCE_ID}", json=change)
    assert (edited.status_code, edited.json()["revision"]) == (200, 2)
    assert client.patch(f"/proposals/{FENCE_ID}", json=change).status_code == 409
    assert client.post(f"/proposals/{FENCE_ID}/approve", json=seen).status_code == 409
    assert client.post(f"/proposals/{FENCE_ID}/execute").status_code == 409

    body = decision_body(client, FENCE_ID)
    approved = client.post(f"/proposals/{FENCE_ID}/approve", json=body)
    assert approved.status_code == 200
    assert approved.json()["execution"]["outcome"] == "created"
    repeated = client.post(f"/proposals/{FENCE_ID}/execute")
    assert (repeated.status_code, repeated.json()["outcome"]) == (200, "deduplicated")

    body = decision_body(client, COMPOST_ID, reason="Not agreed")
    assert client.post(f"/proposals/{COMPOST_ID}/reject", json=body).status_code == 200
    assert client.post(f"/proposals/{COMPOST_ID}/execute").status_code == 409
    body = decision_body(client, DECISION_ID)
    decided = client.post(f"/proposals/{DECISION_ID}/approve", json=body)
    assert (decided.status_code, decided.json()["execution"]) == (200, None)
    assert client.post(f"/proposals/{DECISION_ID}/execute").status_code == 409

    by_status = {
        status: [
            p["proposal_id"] for p in client.get(f"/proposals?status={status}").json()["items"]
        ]
        for status in ("approved", "rejected", "pending")
    }
    assert by_status == {"approved": [2, 3], "rejected": [1], "pending": [4]}
    [item] = client.get("/tracker/items").json()["items"]
    assert item["assignee"] == "Dan Hill"
    log = client.get("/tracker/write-attempts", params={"limit": 2}).json()
    assert [entry["outcome"] for entry in log["items"]] == ["blocked", "blocked"]
    assert log["next_cursor"] is not None
    assert client.post("/tracker/recover").json() == []


def test_failures_and_missing_proposals_have_their_own_status_codes(
    client: TestClient, broken: pytest.MonkeyPatch
) -> None:
    body = decision_body(client, FENCE_ID)

    approved = client.post(f"/proposals/{FENCE_ID}/approve", json=body)
    assert (approved.status_code, approved.json()["execution"]["outcome"]) == (200, "failed")
    assert client.post(f"/proposals/{FENCE_ID}/execute").status_code == 502
    broken.undo()
    [recovered] = client.post("/tracker/recover").json()
    assert recovered["outcome"] == "created"

    for path in ("approve", "reject", "execute"):
        response = client.post(f"/proposals/99/{path}", json=body | {"reason": "x"})
        assert response.status_code == 404


def test_bad_requests_change_nothing_and_do_not_repeat_the_input(client: TestClient) -> None:
    valid = decision_body(client, FENCE_ID)
    change = {"expected_revision": 1, "reviewer": "Rae", "reason": "x", "changes": {"owner": "Bo"}}
    refused = [
        client.post(f"/proposals/{FENCE_ID}/approve", json=valid | {"SECRET": "SECRET"}),
        client.post(
            f"/proposals/{FENCE_ID}/approve", json=valid | {"payload": {"owner": "SECRET"}}
        ),
        client.post(f"/proposals/{FENCE_ID}/approve", json=valid | {"reviewer": "SECRET\n"}),
        client.post(f"/proposals/{FENCE_ID}/approve"),
        client.post(f"/proposals/{FENCE_ID}/reject", json=valid),
        client.patch(f"/proposals/{FENCE_ID}", json=change | {"status": "approved"}),
        client.patch(f"/proposals/{FENCE_ID}", json=change | {"changes": {"SECRET": "SECRET"}}),
        client.patch(f"/proposals/{FENCE_ID}", json=change | {"changes": {"due_date": "SECRET"}}),
        client.patch(f"/proposals/{FENCE_ID}", content=json.dumps(change | {"\ud800": 1})),
    ]

    assert [response.status_code for response in refused] == [422] * len(refused)
    assert "SECRET" not in "".join(response.text for response in refused)
    large = json.dumps(change | {"reason": "x" * 70_000})
    assert client.patch(f"/proposals/{FENCE_ID}", content=large).status_code == 413
    assert client.post("/tracker/items", json={"title": "x"}).status_code == 405
    unchanged = client.get(f"/proposals/{FENCE_ID}").json()
    assert (unchanged["revision"], unchanged["status"], unchanged["reviews"]) == (1, "pending", [])


def test_execution_ignores_content_sent_by_the_caller(client: TestClient) -> None:
    client.post(f"/proposals/{FENCE_ID}/approve", json=decision_body(client, FENCE_ID))
    client.post(f"/proposals/{COMPOST_ID}/execute", json={"title": "x", "status": "approved"})
    client.post(f"/proposals/{FENCE_ID}/execute", json={"title": "Something else"})

    items = client.get("/tracker/items").json()["items"]
    assert [item["title"] for item in items] == ["Paint the fence"]
