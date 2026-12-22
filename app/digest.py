"""The daily digest of one channel: what moved, what needs attention and what is to decide.

Everything comes from records that a person has approved, chosen and worded by fixed rules. No model
is involved. Four conditions are part of the query itself: consent, approval of the current
revision, the channel, and the two cutoffs in time. Nothing is ever added to fill a section.
"""

import sqlite3
from collections import defaultdict
from datetime import date, datetime, time, timedelta
from typing import Any, NamedTuple
from zoneinfo import ZoneInfo

from app.approval import verify_integrity
from app.proposals import PAYLOAD, ProcessingError, load_proposal
from app.schemas import (
    UNSPECIFIED,
    ActionPayload,
    DecisionPayload,
    DigestContent,
    DigestItem,
    Payload,
    RiskPayload,
    SignalPayload,
)

LIMITS = {"moved": 3, "needs_attention": 2, "to_decide": 1}
# If one quote supports items in two sections, the item in the earlier one of these is shown.
CLAIM_ORDER = ("needs_attention", "to_decide", "moved")
SECTION_BY_SIGNAL = {
    "decision": "moved",
    "blocker": "needs_attention",
    "request": "needs_attention",
    "question": "to_decide",
}
# Lower numbers come first. A blocker has stopped work, so it ranks like a high risk.
RANK_BY_SIGNAL = {"decision": 0, "blocker": 0, "question": 0, "request": 3}
RANK_BY_SEVERITY = {"high": 0, "medium": 1, "low": 2, UNSPECIFIED: 2}
MAX_TEXT_CHARACTERS = 300


class Window(NamedTuple):
    """One local day up to the cutoff. Both limits are included."""

    local_date: date
    start: datetime
    cutoff: datetime

    @classmethod
    def until(cls, cutoff: datetime, timezone: ZoneInfo) -> "Window":
        """Return the window that starts at local midnight and ends at ``cutoff``."""
        local = cutoff.astimezone(timezone)
        start = datetime.combine(local.date(), time.min, tzinfo=timezone)
        return cls(local.date(), start, local)


class _Candidate(NamedTuple):
    """An eligible record with what is needed to rank it and to recognize a repeated quote."""

    proposal_id: int
    payload: Payload
    segment_id: str
    quote_start: int
    quote_end: int
    said_at: datetime


# An item belongs to the time its message was sent, or to the end of its meeting. A meeting is
# therefore in exactly one day, and never in a digest that was due while it was still going on.
_ELIGIBLE = """
    SELECT p.proposal_id, r.payload_json, e.segment_id, instr(s.text, e.quote) AS quote_start,
        length(e.quote) AS quote_length, m.sent_at, source.started_at, s.start_seconds
    FROM proposals AS p
    JOIN sources AS source ON source.source_id = p.source_id AND source.consent = 1
    JOIN proposal_revisions AS r
        ON r.proposal_id = p.proposal_id AND r.revision = p.current_revision
    JOIN reviews AS v ON v.proposal_id = p.proposal_id AND v.revision = p.current_revision
        AND v.payload_sha256 = r.payload_sha256 AND v.decision = 'approved'
    JOIN proposal_evidence AS e ON e.proposal_id = p.proposal_id AND e.position = (
        SELECT min(position) FROM proposal_evidence
        WHERE proposal_id = p.proposal_id AND field = 'evidence')
    JOIN segments AS s ON s.segment_id = e.segment_id
    LEFT JOIN chat_messages AS m ON m.segment_id = s.segment_id
    WHERE p.status = 'approved'
        AND coalesce(m.channel_id, source.channel_id) = :channel_id
        AND NOT EXISTS (
            SELECT 1 FROM chat_channels AS c WHERE c.source_id = p.source_id AND c.consent <> 1)
        AND unixepoch(v.decided_at, 'subsec') <= :cutoff
        AND coalesce(
            unixepoch(m.sent_at, 'subsec'),
            unixepoch(source.started_at, 'subsec') + source.duration_seconds
        ) BETWEEN :start AND :cutoff"""


def build_digest(connection: sqlite3.Connection, channel_id: str, window: Window) -> DigestContent:
    """Select, rank and word the items of one channel and day.

    With *a* approved records in the database and *k* eligible ones this takes O(a + k log k) time:
    the query looks at every approved record, and the eligible ones are sorted. A quote is compared
    with at most five others, and at most six items are loaded in full.

    Raises:
        IntegrityError: a selected record was changed outside this application. The digest is then
            not built at all, so that nobody mistakes it for a complete one.
    """
    sections: dict[str, list[_Candidate]] = {name: [] for name in LIMITS}
    limits = {"start": window.start.timestamp(), "cutoff": window.cutoff.timestamp()}
    for row in connection.execute(_ELIGIBLE, {"channel_id": channel_id, **limits}):
        candidate = _as_candidate(row)
        sections[_section_of(candidate.payload)].append(candidate)

    shown: dict[str, list[DigestItem]] = {}
    left_out: dict[str, int] = {}
    used: dict[str, list[_Candidate]] = defaultdict(list)  # the quotes shown, by segment
    for name in CLAIM_ORDER:
        chosen: list[_Candidate] = []
        for candidate in sorted(sections[name], key=_rank):
            if len(chosen) == LIMITS[name]:
                break
            if not any(_quotes_overlap(candidate, other) for other in used[candidate.segment_id]):
                used[candidate.segment_id].append(candidate)
                chosen.append(candidate)
        shown[name] = [_load_item(connection, candidate) for candidate in chosen]
        left_out[name] = len(sections[name]) - len(chosen)
    return DigestContent(**shown, left_out=left_out)


def _as_candidate(row: sqlite3.Row) -> _Candidate:
    offset = timedelta(seconds=row["start_seconds"])
    return _Candidate(
        proposal_id=row["proposal_id"],
        payload=PAYLOAD.validate_json(row["payload_json"]),
        segment_id=row["segment_id"],
        quote_start=row["quote_start"],
        quote_end=row["quote_start"] + row["quote_length"],
        said_at=datetime.fromisoformat(row["sent_at"])
        if row["sent_at"]
        else datetime.fromisoformat(row["started_at"]) + offset,
    )


def _section_of(payload: Payload) -> str:
    if isinstance(payload, SignalPayload):
        return SECTION_BY_SIGNAL[payload.signal]
    return "needs_attention" if isinstance(payload, RiskPayload) else "moved"


def _rank(candidate: _Candidate) -> tuple[Any, ...]:
    """Order within a section. The ID at the end makes the order the same every time.

    Decisions come before actions, and actions with the nearest due date first. Attention goes to
    blockers and high risks, then to other risks by severity, then to requests. Otherwise, what was
    said first has waited longest and comes first.
    """
    payload = candidate.payload
    rank, due = 0, ""
    if isinstance(payload, SignalPayload):
        rank = RANK_BY_SIGNAL[payload.signal]
    elif isinstance(payload, RiskPayload):
        rank = RANK_BY_SEVERITY[payload.severity]
    elif isinstance(payload, ActionPayload):
        rank = 1
        due = payload.due_date  # ISO dates sort by time, and UNSPECIFIED sorts behind all digits
    return rank, due, candidate.said_at, candidate.proposal_id


def _quotes_overlap(first: _Candidate, second: _Candidate) -> bool:
    return first.quote_start < second.quote_end and second.quote_start < first.quote_end


def _load_item(connection: sqlite3.Connection, candidate: _Candidate) -> DigestItem:
    """Check a chosen record against its stored source, and load its evidence and origin."""
    verify_integrity(connection, candidate.proposal_id)
    proposal = load_proposal(connection, candidate.proposal_id)
    if proposal is None:  # impossible within one transaction
        raise ProcessingError("an approved record disappeared")
    review = next(
        review
        for review in reversed(proposal.reviews)
        if review.decision == "approved" and review.revision == proposal.revision
    )
    source = connection.execute(
        "SELECT s.title, c.name FROM sources AS s LEFT JOIN chat_channels AS c"
        " ON c.source_id = s.source_id AND c.channel_id = ? WHERE s.source_id = ?",
        (proposal.evidence[0].channel_id, proposal.source_id),
    ).fetchone()
    # One quote can support several values of a record. It is cited once.
    evidence = {(entry.segment_id, entry.quote): entry for entry in reversed(proposal.evidence)}
    return DigestItem(
        proposal_id=proposal.proposal_id,
        revision=proposal.revision,
        kind=proposal.kind,
        text=describe(proposal.payload),
        human_corrected_fields=proposal.human_corrected_fields,
        reviewer=review.reviewer,
        approved_at=review.decided_at,
        source_id=proposal.source_id,
        # The title of an export names all its channels, which do not belong in this digest.
        source_title=f"Chat channel {source['name']}" if source["name"] else source["title"],
        evidence=list(reversed(evidence.values())),
    )


def describe(payload: Payload) -> str:
    """Word one line. Nothing here says that work is finished, because no source proves it."""
    text = _shorten(payload.description)
    if isinstance(payload, DecisionPayload):
        return f"Decided: {text}"
    if isinstance(payload, ActionPayload):
        owner = "nobody named" if payload.owner == UNSPECIFIED else payload.owner
        due = "no date named" if payload.due_date == UNSPECIFIED else payload.due_date
        return f"Agreed: {text} (owner: {owner}; due: {due})"
    if isinstance(payload, RiskPayload):
        severity = "severity not stated" if payload.severity == UNSPECIFIED else payload.severity
        return f"Risk ({severity}): {text}"
    labels = {
        "decision": "Decided",
        "blocker": "Blocked",
        "request": f"Requested by {payload.author}",
        "question": f"Open question from {payload.author}",
    }
    return f"{labels[payload.signal]}: {text}"


def _shorten(text: str) -> str:
    line = " ".join(text.split())
    if len(line) <= MAX_TEXT_CHARACTERS:
        return line
    return line[: MAX_TEXT_CHARACTERS - 1].rstrip() + "…"
