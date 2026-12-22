"""Human review: editing, approving and rejecting proposals.

A proposal changes state only through the three operations below, and each needs a named person.
Nothing here is triggered by time, by the model or by a missing answer: an unreviewed proposal
stays pending. Every operation is one write transaction that first compares the state with what the
reviewer saw, so of two conflicting requests only the first succeeds.
"""

import json
import sqlite3
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.db import connect, index_proposal, transaction
from app.grounding import add_open_questions
from app.proposals import (
    ProcessingError,
    canonical_json,
    load_proposal,
    require_consent,
    sha256_text,
    utc_now,
)
from app.schemas import (
    UNSPECIFIED,
    ActionChanges,
    ApprovalRequest,
    Correction,
    DecisionChanges,
    EditRequest,
    ProposalDetail,
    ProposalStatus,
    RejectionRequest,
    ReviewRequest,
    RiskChanges,
    SignalChanges,
    SignalPayload,
)

CHANGES_BY_KIND = {
    "action": ActionChanges,
    "decision": DecisionChanges,
    "risk": RiskChanges,
    "signal": SignalChanges,
}


class ProposalNotFoundError(ProcessingError):
    """There is no proposal with this ID."""


class ReviewConflictError(ProcessingError):
    """The proposal is not in the state that the request assumes."""


class InvalidChangeError(ProcessingError):
    """The requested values are not allowed."""


class IntegrityError(ProcessingError):
    """Stored content does not match its hash or its source. This should never happen."""


def edit_proposal(database_path: Path, proposal_id: int, request: EditRequest) -> ProposalDetail:
    """Store corrected values as a new revision, which then needs its own approval.

    An existing approval no longer applies, and its unfinished execution job is cancelled in the
    same transaction. The evidence and all earlier revisions stay as they are.

    Raises:
        ProposalNotFoundError, ConsentMissingError, ReviewConflictError, InvalidChangeError
    """
    with connect(database_path) as connection, transaction(connection):
        proposal = _load_for_review(connection, proposal_id, request)
        changes = _validate_changes(proposal, request.changes)
        old = proposal.payload
        corrections = [
            Correction(field=name, before=getattr(old, name), after=value)
            for name, value in changes.items()
            if getattr(old, name) != value
        ]
        if not corrections:
            raise InvalidChangeError("the request changes nothing")

        changed = {correction.field for correction in corrections}
        # A question about a value that is present, such as "the deadline changed, correct?", stays
        # open until a person sets that value. Questions about missing values are asked anew.
        kept = [
            question
            for question in old.open_questions
            if question.field not in changed and getattr(old, question.field) != UNSPECIFIED
        ]
        updated = {correction.field: correction.after for correction in corrections}
        new = old.model_copy(update=updated)
        if not isinstance(new, SignalPayload):  # a signal has no value that could be missing
            new = add_open_questions(new, kept)
        payload_json = canonical_json(new.model_dump())
        revision = proposal.revision + 1
        connection.execute(
            "INSERT INTO proposal_revisions (proposal_id, revision, payload_json, payload_sha256,"
            " created_at, author, reason, corrections_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                proposal_id,
                revision,
                payload_json,
                sha256_text(payload_json),
                utc_now(),
                request.reviewer,
                request.reason,
                canonical_json([correction.model_dump() for correction in corrections]),
            ),
        )
        _cancel_open_job(connection, proposal_id)
        connection.execute(
            "UPDATE proposals SET current_revision = ?, status = 'pending' WHERE proposal_id = ?",
            (revision, proposal_id),
        )
        index_proposal(connection, proposal_id)
        return _reload(connection, proposal_id)


def approve(database_path: Path, proposal_id: int, request: ApprovalRequest) -> ProposalDetail:
    """Approve exactly the revision and payload that the reviewer saw.

    For an action, the durable request to write it to the tracker is stored in the same
    transaction. Approving the same revision again changes nothing.

    Raises:
        ProposalNotFoundError, ConsentMissingError, ReviewConflictError, IntegrityError
    """
    with connect(database_path) as connection, transaction(connection):
        proposal = _load_for_review(connection, proposal_id, request, allow_executed=True)
        _require_same_payload(proposal, request.payload_sha256)
        if proposal.status is ProposalStatus.APPROVED:
            return proposal
        verify_integrity(connection, proposal_id)

        review_id = _record_review(connection, proposal, request, ProposalStatus.APPROVED)
        if proposal.kind == "action":
            now = utc_now()
            connection.execute(
                "INSERT INTO execution_jobs (proposal_id, review_id, created_at, updated_at)"
                " VALUES (?, ?, ?, ?)",
                (proposal_id, review_id, now, now),
            )
        return _reload(connection, proposal_id)


def reject(database_path: Path, proposal_id: int, request: RejectionRequest) -> ProposalDetail:
    """Reject a proposal for good. An approval can be taken back this way until it is executed.

    Raises:
        ProposalNotFoundError, ConsentMissingError, ReviewConflictError
    """
    with connect(database_path) as connection, transaction(connection):
        proposal = _load_for_review(connection, proposal_id, request)
        _require_same_payload(proposal, request.payload_sha256)
        _cancel_open_job(connection, proposal_id)
        _record_review(connection, proposal, request, ProposalStatus.REJECTED)
        return _reload(connection, proposal_id)


def verify_integrity(connection: sqlite3.Connection, proposal_id: int) -> None:
    """Check the current payload against its hash and every quote against the stored source.

    Used before approval and again before execution. Takes time linear in the length of the cited
    segments, which are found through the primary key.

    Raises:
        IntegrityError: something was changed outside this application.
    """
    row = connection.execute(
        "SELECT payload_json, payload_sha256 FROM proposals p JOIN proposal_revisions r"
        " ON r.proposal_id = p.proposal_id AND r.revision = p.current_revision"
        " WHERE p.proposal_id = ?",
        (proposal_id,),
    ).fetchone()
    if row is None or sha256_text(row["payload_json"]) != row["payload_sha256"]:
        raise IntegrityError("the stored payload does not match its hash")
    evidence = connection.execute(
        "SELECT e.field, e.quote, s.text, s.source_id = p.source_id AS same_source"
        " FROM proposal_evidence e JOIN segments s USING (segment_id)"
        " JOIN proposals p USING (proposal_id) WHERE e.proposal_id = ?",
        (proposal_id,),
    ).fetchall()
    if not any(entry["field"] == "evidence" for entry in evidence):
        raise IntegrityError("the proposal has no evidence")
    for entry in evidence:
        if not (
            entry["same_source"] and entry["quote"].strip() and entry["quote"] in entry["text"]
        ):
            raise IntegrityError("a quote is not in the segment it cites")


# --- Shared steps -----------------------------------------------------------------------------


def _load_for_review(
    connection: sqlite3.Connection,
    proposal_id: int,
    request: ReviewRequest,
    allow_executed: bool = False,
) -> ProposalDetail:
    """Load a proposal and check that it may still be reviewed and is what the reviewer saw."""
    proposal = load_proposal(connection, proposal_id)
    if proposal is None:
        raise ProposalNotFoundError("No proposal has this ID.")
    require_consent(connection, proposal.source_id)
    if proposal.revision != request.expected_revision:
        raise ReviewConflictError(
            f"revision {request.expected_revision} is not current; review revision "
            f"{proposal.revision} instead"
        )
    if proposal.status is ProposalStatus.REJECTED:
        raise ReviewConflictError("the proposal was rejected, which is final")
    if proposal.execution_status == "succeeded" and not allow_executed:
        raise ReviewConflictError("a tracker item exists, so the proposal can no longer change")
    return proposal


def _require_same_payload(proposal: ProposalDetail, expected_sha256: str) -> None:
    if proposal.payload_sha256 != expected_sha256:
        raise ReviewConflictError("the payload hash does not match the current revision")


def _validate_changes(proposal: ProposalDetail, changes: dict[str, Any]) -> dict[str, Any]:
    """Accept only the editable fields of this kind, and report problems without the values."""
    try:
        # Validating JSON text applies the same strict rules to HTTP and to direct calls.
        valid = CHANGES_BY_KIND[proposal.kind].model_validate_json(json.dumps(changes))
    except (TypeError, ValueError) as error:
        if not isinstance(error, ValidationError):
            raise InvalidChangeError("changes: must be plain JSON values") from None
        problems = "; ".join(
            "only editable fields are allowed"
            if item["type"] == "extra_forbidden"
            else f"{'.'.join(map(str, item['loc']))}: {item['msg']}"
            for item in error.errors(include_url=False, include_input=False)
        )
        raise InvalidChangeError(f"changes: {problems}") from None
    return valid.model_dump(exclude_unset=True)


def _record_review(
    connection: sqlite3.Connection,
    proposal: ProposalDetail,
    request: ApprovalRequest | RejectionRequest,
    decision: ProposalStatus,
) -> int:
    cursor = connection.execute(
        "INSERT INTO reviews (proposal_id, revision, payload_sha256, decision, reviewer, reason,"
        " decided_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (
            proposal.proposal_id,
            proposal.revision,
            proposal.payload_sha256,
            decision.value,
            request.reviewer,
            request.reason,
            utc_now(),
        ),
    )
    connection.execute(
        "UPDATE proposals SET status = ? WHERE proposal_id = ?",
        (decision.value, proposal.proposal_id),
    )
    index_proposal(connection, proposal.proposal_id)
    return cursor.lastrowid or 0


def _cancel_open_job(connection: sqlite3.Connection, proposal_id: int) -> None:
    connection.execute(
        "UPDATE execution_jobs SET status = 'cancelled', updated_at = ?"
        " WHERE proposal_id = ? AND status IN ('queued', 'failed')",
        (utc_now(), proposal_id),
    )


def _reload(connection: sqlite3.Connection, proposal_id: int) -> ProposalDetail:
    proposal = load_proposal(connection, proposal_id)
    if proposal is None:
        raise ProposalNotFoundError("No proposal has this ID.")
    return proposal
