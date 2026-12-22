"""Writing approved actions to the tracker, exactly once.

This is the only module that creates tracker items. It never takes content from a caller: a request
names a proposal, and everything else is loaded from the database and checked again. Retrying needs
no new approval as long as the approved payload is unchanged.
"""

import sqlite3
from pathlib import Path
from typing import NamedTuple

from app import approval
from app.adapters import TrackerError, create_tracker
from app.config import Settings
from app.db import connect, transaction
from app.proposals import ProcessingError, load_proposal, require_consent, utc_now
from app.schemas import (
    UNSPECIFIED,
    ActionPayload,
    ApprovalRequest,
    ApprovalResult,
    NewTrackerItem,
    Page,
    ProposalDetail,
    TrackerItem,
    WriteAttempt,
    WriteOutcome,
)


class ExecutionBlockedError(ProcessingError):
    """A safety check refused the write, as ``attempt`` in the log says. Nothing was sent."""

    def __init__(self, attempt: WriteAttempt) -> None:
        super().__init__(attempt.reason)
        self.attempt = attempt


class _NotExecutableError(ProcessingError):
    """The stored state does not allow a write."""


class _Approved(NamedTuple):
    """An action that has passed every check, inside the transaction that will execute it."""

    proposal: ProposalDetail
    payload: ActionPayload
    job: sqlite3.Row


def approve_and_execute(
    database_path: Path, proposal_id: int, request: ApprovalRequest, settings: Settings
) -> ApprovalResult:
    """Approve a proposal and, if it is an action, write it to the tracker.

    The approval is committed first. If the write then fails, or the process dies in between, the
    approval and the queued job remain and can be executed later.
    """
    proposal = approval.approve(database_path, proposal_id, request)
    if proposal.kind != "action":
        return ApprovalResult(proposal=proposal, execution=None)
    try:
        attempt = execute(database_path, proposal_id, settings)
    except ExecutionBlockedError as error:  # for example edited by someone else in between
        attempt = error.attempt
    with connect(database_path) as connection:
        current = load_proposal(connection, proposal_id)
    return ApprovalResult(proposal=current or proposal, execution=attempt)


def execute(database_path: Path, proposal_id: int, settings: Settings) -> WriteAttempt:
    """Write one approved action to the tracker, unless that has already been done.

    Checks, tracker write, job status and log entry share one write transaction. An edit or a
    second execution therefore happens completely before or completely after it. If anything goes
    wrong, that transaction is rolled back and the attempt is logged in a new one.

    Returns the log entry: created, deduplicated or failed.

    Raises:
        ExecutionBlockedError: a check refused the write. This is logged as well.
        ProposalNotFoundError: there is no such proposal. This is logged as well.
    """
    try:
        with connect(database_path) as connection, transaction(connection):
            return _execute(connection, proposal_id, settings)
    except ProcessingError as error:
        attempt = _log_after_rollback(database_path, proposal_id, WriteOutcome.BLOCKED, str(error))
        if isinstance(error, approval.ProposalNotFoundError):
            raise
        raise ExecutionBlockedError(attempt) from None
    except TrackerError as error:
        return _log_after_rollback(database_path, proposal_id, WriteOutcome.FAILED, str(error))
    except Exception as error:
        reason = f"unexpected {type(error).__name__}"
        _log_after_rollback(database_path, proposal_id, WriteOutcome.FAILED, reason)
        raise


def recover(database_path: Path, settings: Settings, limit: int) -> list[WriteAttempt]:
    """Execute jobs that are still queued or failed, oldest first, for example after a restart.

    A job that is blocked or fails does not stop the others. Returns one log entry per job.
    """
    with connect(database_path) as connection:
        jobs = connection.execute(
            "SELECT proposal_id FROM execution_jobs WHERE status IN ('queued', 'failed')"
            " ORDER BY job_id LIMIT ?",
            (limit,),
        ).fetchall()
    attempts = []
    for job in jobs:
        try:
            attempts.append(execute(database_path, job["proposal_id"], settings))
        except ExecutionBlockedError as error:
            attempts.append(error.attempt)
    return attempts


def _execute(connection: sqlite3.Connection, proposal_id: int, settings: Settings) -> WriteAttempt:
    approved = _load_approved(connection, proposal_id)
    if approved.job["status"] == "succeeded":
        return _log(
            connection,
            proposal_id,
            WriteOutcome.DEDUPLICATED,
            "the tracker item already exists",
            approved.job["job_id"],
            approved.job["tracker_item_id"],
        )
    new_item = _build_item(approved)
    write = create_tracker(settings, connection).create_item(
        new_item, _idempotency_key(connection, proposal_id)
    )
    if not write.created and write.item.description != new_item.description:
        raise TrackerError("the tracker already has an item for this proposal with other content")
    connection.execute(
        "UPDATE execution_jobs SET status = 'succeeded', tracker_item_id = ?, updated_at = ?"
        " WHERE job_id = ?",
        (write.item.item_id, utc_now(), approved.job["job_id"]),
    )
    return _log(
        connection,
        proposal_id,
        WriteOutcome.CREATED if write.created else WriteOutcome.DEDUPLICATED,
        "written to the tracker" if write.created else "the tracker item already existed",
        approved.job["job_id"],
        write.item.item_id,
    )


def _load_approved(connection: sqlite3.Connection, proposal_id: int) -> _Approved:
    """Load a proposal and check everything that a tracker write depends on.

    Raises:
        ProcessingError: the reason why nothing may be written.
    """
    proposal = load_proposal(connection, proposal_id)
    if proposal is None:
        raise approval.ProposalNotFoundError("No proposal has this ID.")
    if not isinstance(proposal.payload, ActionPayload) or proposal.kind != "action":
        raise _NotExecutableError("only actions are written to the tracker")
    if proposal.status != "approved":
        raise _NotExecutableError(f"the proposal is {proposal.status.value}, not approved")
    require_consent(connection, proposal.source_id)
    approval.verify_integrity(connection, proposal_id)
    # The job names the approval, and the approval names the revision and the payload hash.
    job = connection.execute(
        "SELECT j.*, v.revision, v.payload_sha256, v.decision FROM execution_jobs AS j"
        " JOIN reviews AS v USING (review_id)"
        " WHERE j.proposal_id = ? AND v.proposal_id = j.proposal_id AND j.status <> 'cancelled'",
        (proposal_id,),
    ).fetchone()
    if job is None:
        raise _NotExecutableError("there is no valid execution job for this approval")
    if job["decision"] != "approved" or job["revision"] != proposal.revision:
        raise _NotExecutableError("the approval does not cover the current revision")
    if job["payload_sha256"] != proposal.payload_sha256:
        raise _NotExecutableError("the payload is not the one that was approved")
    return _Approved(proposal, proposal.payload, job)


def _idempotency_key(connection: sqlite3.Connection, proposal_id: int) -> str:
    """Return a key that stays the same for a proposal across revisions, retries and restarts."""
    row = connection.execute(
        "SELECT source_id, identity_sha256 FROM proposals WHERE proposal_id = ?", (proposal_id,)
    ).fetchone()
    return f"{row['source_id']}:{row['identity_sha256']}"


def _build_item(approved: _Approved) -> NewTrackerItem:
    """Describe the approved action, its source and what a person changed about it."""
    proposal, payload = approved.proposal, approved.payload
    evidence = next(entry for entry in proposal.evidence if entry.field == "evidence")
    review = next(
        r
        for r in proposal.reviews
        if r.decision == "approved" and r.revision == approved.job["revision"]
    )

    def origin(field: str, otherwise: str = "") -> str:
        corrected = field in proposal.human_corrected_fields
        return " (set by a reviewer, not taken from the source)" if corrected else otherwise

    said = f' (said as "{payload.due_text}")' if payload.due_text else ""
    lines = [
        f"Action: {_one_line(payload.description)}{origin('description')}",
        f"Owner: {payload.owner}{origin('owner')}",
        f"Due date: {payload.due_date}{origin('due_date', said)}",
        *(f"Open question: {_one_line(q.question)}" for q in payload.open_questions),
        "",
        f'Quote: "{evidence.quote}"',
        f"Speaker: {evidence.speaker}",
        f"Source: {proposal.source_id}, segment {evidence.segment_id}, at {evidence.timestamp}",
        "",
        f"Approved by {review.reviewer} (self-declared) at {review.decided_at}",
        f"Proposal {proposal.proposal_id}, revision {review.revision}, "
        f"payload SHA-256 {review.payload_sha256}",
    ]
    return NewTrackerItem(
        title=_one_line(payload.description)[:200],
        description="\n".join(lines),
        assignee=None if payload.owner == UNSPECIFIED else payload.owner,
        due_date=None if payload.due_date == UNSPECIFIED else payload.due_date,
    )


def _one_line(text: str) -> str:
    return " ".join(text.split())


# --- Write log ------------------------------------------------------------------------------------


def _log_after_rollback(
    database_path: Path, proposal_id: int, outcome: WriteOutcome, reason: str
) -> WriteAttempt:
    """Record an attempt whose own transaction was rolled back.

    The job may have been cancelled in the meantime, so only one that is still open is marked.
    """
    with connect(database_path) as connection, transaction(connection):
        job = connection.execute(
            "SELECT job_id FROM execution_jobs"
            " WHERE proposal_id = ? AND status IN ('queued', 'failed')",
            (proposal_id,),
        ).fetchone()
        job_id = job["job_id"] if job else None
        if outcome is WriteOutcome.FAILED:
            connection.execute(
                "UPDATE execution_jobs SET status = 'failed', updated_at = ? WHERE job_id = ?",
                (utc_now(), job_id),
            )
        return _log(connection, proposal_id, outcome, reason, job_id)


def _log(
    connection: sqlite3.Connection,
    proposal_id: int,
    outcome: WriteOutcome,
    reason: str,
    job_id: int | None,
    tracker_item_id: str | None = None,
) -> WriteAttempt:
    row = connection.execute(
        "INSERT INTO write_attempts (attempted_at, proposal_id, job_id, outcome, reason,"
        " tracker_item_id) VALUES (?, ?, ?, ?, ?, ?) RETURNING *",
        (utc_now(), proposal_id, job_id, outcome.value, reason, tracker_item_id),
    ).fetchone()
    return WriteAttempt.model_validate(dict(row))


def list_write_attempts(database_path: Path, limit: int, before: int) -> Page[WriteAttempt]:
    """Return the write log, newest first."""
    with connect(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM write_attempts WHERE attempt_id < ? ORDER BY attempt_id DESC LIMIT ?",
            (before, limit + 1),
        ).fetchall()
    items = [WriteAttempt.model_validate(dict(row)) for row in rows[:limit]]
    return Page(items=items, next_cursor=items[-1].attempt_id if len(rows) > limit else None)


def list_items(
    database_path: Path, settings: Settings, limit: int, after: str | None = None
) -> Page[TrackerItem]:
    """Return the tracker's items through its adapter."""
    with connect(database_path) as connection:
        found = create_tracker(settings, connection).list_items(limit + 1, after)
    items = found[:limit]
    return Page(items=items, next_cursor=items[-1].item_id if len(found) > limit else None)
