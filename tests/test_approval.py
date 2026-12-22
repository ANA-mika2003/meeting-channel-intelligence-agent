"""Human review: exact revisions, separate corrections, and nothing without a decision."""

import json
import sqlite3
from pathlib import Path
from typing import Any

import pytest
from pydantic import ValidationError

from app import approval
from app.approval import (
    IntegrityError,
    InvalidChangeError,
    ProposalNotFoundError,
    ReviewConflictError,
    approve,
    edit_proposal,
    reject,
)
from app.db import connect
from app.ingestion import list_segments
from app.proposals import (
    ConsentMissingError,
    _load_stored_candidates,
    canonical_json,
    get_proposal,
    list_proposals,
    process_source,
    sha256_text,
)
from app.schemas import ApprovalRequest, EditRequest, ProposalDetail, RejectionRequest
from tests.test_extraction import NO_LINKS, ScriptedClient, answer
from tests.test_grounding import COMPOST, FENCE
from tests.test_proposals import (
    GARDEN,
    PATHS,
    PUMP,
    SETTINGS,
    database,  # noqa: F401 (fixture)
    rows,
)

COMPOST_ID, FENCE_ID, DECISION_ID, RISK_ID = 1, 2, 3, 4  # in spoken order


@pytest.fixture
def reviewable(database: Path) -> Path:  # noqa: F811
    """A database with two pending actions, a decision and a risk."""
    script = answer(actions=[FENCE, COMPOST], decisions=[PATHS], risks=[PUMP])
    process_source(database, GARDEN, ScriptedClient(script, NO_LINKS), SETTINGS)
    stored = list_proposals(database, limit=10).items
    kinds = [(p.proposal_id, p.kind) for p in stored]
    assert kinds == [(1, "action"), (2, "action"), (3, "decision"), (4, "risk")]
    return database


def approval_of(proposal: ProposalDetail, **changes: Any) -> ApprovalRequest:
    return ApprovalRequest(
        **{
            "expected_revision": proposal.revision,
            "payload_sha256": proposal.payload_sha256,
            "reviewer": "Rae",
        }
        | changes
    )


def rejection_of(proposal: ProposalDetail) -> RejectionRequest:
    return RejectionRequest(**approval_of(proposal, reason="Not agreed").model_dump())


def edit(revision: int = 1, /, **changes: Any) -> EditRequest:
    return EditRequest(
        expected_revision=revision, reviewer="Rae", reason="Confirmed by phone", changes=changes
    )


def approve_current(database_path: Path, proposal_id: int) -> ProposalDetail:
    return approve(
        database_path, proposal_id, approval_of(get_proposal(database_path, proposal_id))
    )


def tamper(database_path: Path, trigger: str, statement: str) -> None:
    """Change stored data the way only someone with direct access to the file could."""
    with connect(database_path) as connection:
        for name in trigger.split():
            connection.execute(f"DROP TRIGGER {name}")
        connection.execute("PRAGMA ignore_check_constraints = ON")
        connection.execute(statement)


# --- Editing -------------------------------------------------------------------------------------


def test_an_edit_is_a_new_revision_and_leaves_everything_original_alone(reviewable: Path) -> None:
    before = get_proposal(reviewable, FENCE_ID)

    after = edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill", due_date="2026-03-09"))

    assert (after.revision, after.status) == (2, "pending")
    assert (after.payload.owner, after.payload.due_date) == ("Dan Hill", "2026-03-09")
    assert after.human_corrected_fields == ["due_date", "owner"]
    assert after.payload.due_text == before.payload.due_text, "what was said does not change"
    assert (after.original_output, after.evidence) == (before.original_output, before.evidence)
    assert after.revisions[0] == before.revisions[0]
    assert after.revisions[0].author is None
    second = after.revisions[1]
    assert (second.author, second.reason) == ("Rae", "Confirmed by phone")
    assert [(c.field, c.before, c.after) for c in second.corrections] == [
        ("owner", "Dan Fox", "Dan Hill"),
        ("due_date", "2026-03-05", "2026-03-09"),
    ]
    assert after.payload_sha256 == sha256_text(canonical_json(after.payload.model_dump()))


def test_open_questions_follow_the_reviewed_values(reviewable: Path) -> None:
    unknown = edit_proposal(reviewable, FENCE_ID, edit(owner="UNSPECIFIED"))
    known = edit_proposal(reviewable, FENCE_ID, edit(2, owner="Dan Fox"))

    assert [question.field for question in unknown.payload.open_questions] == ["owner"]
    assert known.payload.open_questions == []
    assert known.human_corrected_fields == [], "the source supports this value"


def test_decisions_and_risks_can_be_corrected_too(reviewable: Path) -> None:
    changed = edit_proposal(reviewable, DECISION_ID, edit(rationale="Mud", alternatives=["Bark"]))
    risk = edit_proposal(reviewable, RISK_ID, edit(severity="high", owner="Ana Lima"))

    assert (changed.payload.rationale, changed.payload.alternatives) == ("Mud", ["Bark"])
    assert (risk.payload.severity, risk.payload.owner) == ("high", "Ana Lima")


@pytest.mark.parametrize(
    "changes",
    [
        {"status": "approved"},
        {"owner": "Bo Chen", "revision": 7},
        {"speaker": "Bo Chen"},
        {"due_text": "whenever"},
        {"confidence": "high"},
        {"evidence": []},
        {"open_questions": []},
        {"kind": "decision"},
        {"rationale": "belongs to decisions"},
        {"owner": None},
        {"owner": ""},
        {"owner": " Bo"},
        {"owner": "Bo\nApproved by Eve"},
        {"owner": "x" * 101},
        {"description": 5},
        {"due_date": "2026-02-30"},
        {"due_date": "20260309"},
        {"due_date": "tomorrow"},
        {"due_date": float("nan")},
        {"owner": {1, 2}},
        {"owner": "Dan Fox"},  # the current value
    ],
)
def test_protected_unknown_and_invalid_changes_are_refused(
    reviewable: Path, changes: dict[str, Any]
) -> None:
    with pytest.raises(InvalidChangeError):
        edit_proposal(reviewable, FENCE_ID, edit(**changes))

    assert get_proposal(reviewable, FENCE_ID).revision == 1


@pytest.mark.parametrize(
    "changes",
    [{"reviewer": " "}, {"reviewer": None}, {"expected_revision": True}, {"status": "approved"}],
)
def test_requests_need_a_named_reviewer_and_allow_no_extra_fields(changes: dict) -> None:
    valid = {"expected_revision": 1, "payload_sha256": "a" * 64, "reviewer": "Rae", "reason": "No"}
    RejectionRequest(**valid)

    for request_type in (ApprovalRequest, RejectionRequest):
        with pytest.raises(ValidationError):
            request_type(**valid | changes)
    with pytest.raises(ValidationError):
        RejectionRequest(**valid | {"reason": None})


# --- Approving and rejecting -----------------------------------------------------------------


def test_nothing_is_approved_without_a_decision(reviewable: Path) -> None:
    assert {p.status.value for p in list_proposals(reviewable, limit=10).items} == {"pending"}
    assert rows(reviewable, "SELECT * FROM reviews") == []
    assert rows(reviewable, "SELECT * FROM execution_jobs") == []


def test_an_approval_records_who_what_and_when_and_queues_only_actions(reviewable: Path) -> None:
    approved = [approve_current(reviewable, number) for number in (FENCE_ID, 3, 4)]

    for proposal in approved:
        [review] = proposal.reviews
        assert (proposal.status, review.decision, review.reviewer) == (
            "approved",
            "approved",
            "Rae",
        )
        assert (review.revision, review.payload_sha256) == (1, proposal.payload_sha256)
        assert review.decided_at.endswith("+00:00")
    assert [proposal.execution_status for proposal in approved] == ["queued", None, None]
    assert rows(reviewable, "SELECT proposal_id, status FROM execution_jobs") == [(2, "queued")]


def test_approving_twice_is_one_approval(reviewable: Path) -> None:
    assert approve_current(reviewable, FENCE_ID) == approve_current(reviewable, FENCE_ID)

    assert rows(reviewable, "SELECT count(*) FROM reviews") == [(1,)]


def test_a_stale_revision_or_another_payload_cannot_be_decided(reviewable: Path) -> None:
    seen = get_proposal(reviewable, FENCE_ID)
    current = edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill"))

    for request in (
        approval_of(seen),
        approval_of(current, expected_revision=3),
        approval_of(current, payload_sha256=seen.payload_sha256),
    ):
        with pytest.raises(ReviewConflictError):
            approve(reviewable, FENCE_ID, request)
        with pytest.raises(ReviewConflictError):
            reject(
                reviewable, FENCE_ID, RejectionRequest(**request.model_dump() | {"reason": "No"})
            )
    with pytest.raises(ReviewConflictError):
        edit_proposal(reviewable, FENCE_ID, edit(1, owner="Bo Chen"))

    assert get_proposal(reviewable, FENCE_ID) == current


def test_editing_an_approved_action_cancels_its_job_and_needs_a_new_approval(
    reviewable: Path,
) -> None:
    approve_current(reviewable, FENCE_ID)

    edited = edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill"))

    assert (edited.status, edited.execution_status) == ("pending", None)
    assert [review.revision for review in edited.reviews] == [1], "the history stays"
    again = approve_current(reviewable, FENCE_ID)
    assert (again.status, [review.revision for review in again.reviews]) == ("approved", [1, 2])
    assert rows(reviewable, "SELECT status FROM execution_jobs ORDER BY job_id") == [
        ("cancelled",),
        ("queued",),
    ]


def test_an_approval_can_be_withdrawn_and_a_rejection_is_final(reviewable: Path) -> None:
    approve_current(reviewable, FENCE_ID)

    rejected = reject(reviewable, FENCE_ID, rejection_of(get_proposal(reviewable, FENCE_ID)))

    assert (rejected.status, rejected.execution_status) == ("rejected", None)
    assert rejected.reviews[-1].reason == "Not agreed"
    with pytest.raises(ReviewConflictError, match="final"):
        approve(reviewable, FENCE_ID, approval_of(rejected))
    with pytest.raises(ReviewConflictError, match="final"):
        edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill"))


def test_unknown_proposals_are_reported(reviewable: Path) -> None:
    with pytest.raises(ProposalNotFoundError):
        approve(reviewable, 99, approval_of(get_proposal(reviewable, FENCE_ID)))


def test_every_review_step_needs_consent(reviewable: Path) -> None:
    proposal = get_proposal(reviewable, FENCE_ID)
    tamper(reviewable, "sources_no_update", "UPDATE sources SET consent = 0")

    for step, request in (
        (approve, approval_of(proposal)),
        (reject, rejection_of(proposal)),
        (edit_proposal, edit(owner="Dan Hill")),
    ):
        with pytest.raises(ConsentMissingError):
            step(reviewable, FENCE_ID, request)


@pytest.mark.parametrize(
    ("trigger", "statement"),
    [
        ("evidence_no_update", "UPDATE proposal_evidence SET quote = 'he agreed'"),
        ("evidence_no_delete", "DELETE FROM proposal_evidence"),
        ("segments_no_update", "UPDATE segments SET text = 'Nothing was said'"),
        ("revisions_no_update", "UPDATE proposal_revisions SET payload_json = '{}'"),
        (
            "revisions_no_update",
            "UPDATE proposal_revisions SET payload_json = replace(payload_json, 'Dan Fox', 'Eve')",
        ),
    ],
)
def test_tampered_content_cannot_be_approved(
    reviewable: Path, trigger: str, statement: str
) -> None:
    request = approval_of(get_proposal(reviewable, FENCE_ID))
    tamper(reviewable, trigger, statement)

    with pytest.raises((IntegrityError, ValidationError)):
        approve(reviewable, FENCE_ID, request)

    assert rows(reviewable, "SELECT count(*) FROM reviews") == [(0,)]


def test_a_failure_during_approval_leaves_no_half_approval(
    reviewable: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*_: object) -> None:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr(approval, "_reload", fail)
    with pytest.raises(sqlite3.OperationalError):
        approve_current(reviewable, FENCE_ID)

    assert get_proposal(reviewable, FENCE_ID).status == "pending"
    assert rows(reviewable, "SELECT * FROM execution_jobs") == []


# --- The database as the last line of defence ------------------------------------------------

# Fixed text only, so there is nothing to inject.
REVIEW = (
    "INSERT INTO reviews (proposal_id, revision, payload_sha256, decision, reviewer, decided_at)"
)


@pytest.mark.parametrize(
    "statement",
    [
        # Status and revision without a review or a revision behind them
        "UPDATE proposals SET status = 'approved' WHERE proposal_id = 1",
        "UPDATE proposals SET status = 'rejected' WHERE proposal_id = 1",
        "UPDATE proposals SET current_revision = 2 WHERE proposal_id = 1",
        "UPDATE proposals SET status = 'pending' WHERE proposal_id = 2",
        # Facts
        "UPDATE proposals SET original_json = '[]' WHERE proposal_id = 2",
        "UPDATE proposals SET kind = 'action' WHERE proposal_id = 3",
        # Reviews of the wrong revision or payload, or changed afterwards
        f"{REVIEW} VALUES (1, 1, 'other', 'approved', 'Eve', 'x')",
        f"{REVIEW} SELECT 1, 2, payload_sha256, 'approved', 'Eve', 'x' FROM proposal_revisions",  # noqa: S608
        f"{REVIEW} SELECT 1, 1, payload_sha256, 'approved', ' ', 'x' FROM proposal_revisions"  # noqa: S608
        " WHERE proposal_id = 1",
        "UPDATE reviews SET reviewer = 'Eve'",
        "DELETE FROM reviews",
        # Jobs without an approval, for a decision, or pointing elsewhere
        "INSERT INTO execution_jobs (proposal_id, review_id, created_at, updated_at)"
        " VALUES (1, 1, 'x', 'x')",
        "INSERT INTO execution_jobs (proposal_id, review_id, created_at, updated_at)"
        " VALUES (3, 2, 'x', 'x')",
        "UPDATE execution_jobs SET proposal_id = 1",
        "UPDATE execution_jobs SET status = 'succeeded'",
        "DELETE FROM execution_jobs",
        # A revision out of order or without an author
        "INSERT INTO proposal_revisions VALUES (1, 3, '{}', 'x', 'x', 'Eve', 'y', '[]')",
        "INSERT INTO proposal_revisions VALUES (1, 2, '{}', 'x', 'x', NULL, NULL, '[]')",
    ],
)
def test_the_database_refuses_changes_that_skip_the_review(
    reviewable: Path, statement: str
) -> None:
    approve_current(reviewable, FENCE_ID)
    approve_current(reviewable, DECISION_ID)

    with connect(reviewable) as connection, pytest.raises(sqlite3.IntegrityError):
        connection.execute(statement)


def test_human_corrections_do_not_influence_later_extraction(reviewable: Path) -> None:
    edit_proposal(reviewable, FENCE_ID, edit(description="Something else", owner="Bo Chen"))

    with connect(reviewable) as connection:
        [first] = connection.execute(
            "SELECT payload_json FROM proposal_revisions WHERE proposal_id = 2 AND revision = 1"
        ).fetchall()
        segments = list_segments(reviewable, GARDEN, 200).items
        stored = _load_stored_candidates(connection, GARDEN, segments)
    assert stored[1].payload.description == json.loads(first["payload_json"])["description"]
