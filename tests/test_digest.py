"""Digest selection: approved, consented, of this channel and day, cited, and never padded.

Approvals get a simulated time here, by replacing the clock of the approval service. The application
itself has no way to set one.
"""

import json
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch
from zoneinfo import ZoneInfo

import pytest

from app import digest
from app.approval import IntegrityError, approve, edit_proposal, reject
from app.chat import ingest_chat
from app.db import connect, initialize_database
from app.digest import Window, build_digest
from app.ingestion import ingest_meeting
from app.proposals import get_proposal, list_proposals, process_source
from app.schemas import ActionPayload, DecisionPayload, DigestContent, DigestItem, RiskPayload
from tests.fakes import SortingClient
from tests.test_approval import approval_of, edit, rejection_of, tamper
from tests.test_chat import as_source, channel, make_export, message
from tests.test_extraction import NO_LINKS, ScriptedClient, answer
from tests.test_grounding import COMPOST, FENCE
from tests.test_proposals import METADATA, PATHS, PUMP, SETTINGS, TRANSCRIPT
from tests.test_proposals import as_source as as_text

LONDON = ZoneInfo("Europe/London")
DAY = "2026-03-04"
CUTOFF = datetime.fromisoformat(f"{DAY}T18:30:00+00:00")
IN_TIME = f"{DAY}T18:20:00+00:00"
COMPOST_ID, FENCE_ID, DECISION_ID, RISK_ID = 1, 2, 3, 4


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "digest.db"
    initialize_database(path)
    return path


def add_meeting(path: Path, **changes: Any) -> None:
    """A one-minute meeting of the channel "beds" with two actions, a decision and a risk."""
    metadata = METADATA | {"channel_id": "beds"} | changes
    ingest_meeting(path, as_text(json.dumps(metadata)), as_text(TRANSCRIPT))
    script = answer(actions=[FENCE, COMPOST], decisions=[PATHS], risks=[PUMP])
    client = ScriptedClient(script, NO_LINKS)
    process_source(path, metadata["source_id"], client, SETTINGS)


def add_messages(path: Path, *messages: tuple[str, str], **changes: Any) -> None:
    """Chat messages of the channel "beds", one per minute from 09:01, as (class, text)."""
    classes = {text: label for label, text in messages}
    raw = [
        message(n, "beds", text, timestamp=f"{DAY}T09:{n:02}:00+00:00")
        for n, (_, text) in enumerate(messages, start=1)
    ]
    export = make_export(
        messages=raw, channels=[channel("beds"), channel("tools")], exported_at=f"{DAY}T23:00:00Z"
    )
    client = SortingClient(lambda line: classes[line["text"]])
    ingest_chat(path, as_source(export | changes), SETTINGS, lambda: client)


def approve_at(path: Path, moment: str, *proposal_ids: int) -> None:
    """Approve proposals, or all of them, at a simulated time."""
    ids = proposal_ids or [p.proposal_id for p in list_proposals(path, 200).items]
    with patch("app.approval.utc_now", return_value=moment):
        for proposal_id in ids:
            approve(path, proposal_id, approval_of(get_proposal(path, proposal_id)))


def build(
    path: Path, cutoff: datetime = CUTOFF, channel_id: str = "beds", timezone: ZoneInfo = LONDON
) -> DigestContent:
    with connect(path) as connection:
        return build_digest(connection, channel_id, Window.until(cutoff, timezone))


def shown(content: DigestContent) -> list[DigestItem]:
    return [*content.moved, *content.needs_attention, *content.to_decide]


def texts(items: list[DigestItem]) -> list[str]:
    return [item.text for item in items]


# --- Content --------------------------------------------------------------------------------------


def test_a_digest_combines_the_meetings_and_messages_of_a_channel(database: Path) -> None:
    add_meeting(database)
    add_messages(
        database,
        ("blocker", "The gate is locked."),
        ("question", "Which seeds do we buy?"),
        ("noise", "Nice weather!"),
    )
    approve_at(database, IN_TIME)

    content = build(database)

    assert texts(content.moved) == [
        "Decided: Use gravel paths",
        "Agreed: Paint the fence (owner: Dan Fox; due: 2026-03-05)",
        "Agreed: Order the rose compost (owner: Bo Chen; due: 2026-03-06)",
    ]
    assert texts(content.needs_attention) == [
        "Blocked: The gate is locked.",
        "Risk (medium): The pump fails and the seedlings die",
    ]
    assert texts(content.to_decide) == ["Open question from Ana Lima: Which seeds do we buy?"]
    assert content.left_out == {"moved": 0, "needs_attention": 0, "to_decide": 0}


def test_every_item_cites_literal_stored_evidence(database: Path) -> None:
    add_meeting(database)
    add_messages(database, ("question", "Which seeds\n do we buy?"))
    approve_at(database, IN_TIME)

    content = build(database)

    with connect(database) as connection:
        stored = dict(connection.execute("SELECT segment_id, text FROM segments").fetchall())
    for item in shown(content):
        assert item.evidence
        for entry in item.evidence:
            assert entry.quote in stored[entry.segment_id]
            assert entry.segment_id.startswith(item.source_id)
        quotes = [(entry.segment_id, entry.quote) for entry in item.evidence]
        assert len(quotes) == len(set(quotes))
        assert (item.reviewer, item.approved_at) == ("Rae", IN_TIME)
    [question] = content.to_decide
    assert question.evidence[0].message_id == "m-001"
    assert question.evidence[0].timestamp == f"{DAY}T09:01:00+00:00"
    assert question.source_title == "Chat channel beds", "other channels are not named"


def test_nothing_is_invented_for_an_empty_day(database: Path) -> None:
    assert shown(build(database)) == []
    add_meeting(database)
    assert shown(build(database)) == [], "pending proposals do not count"


def test_sections_are_limited_and_say_what_was_left_out(database: Path) -> None:
    labels = ("decision", "blocker", "question")
    add_messages(database, *((label, f"{label} {n}") for label in labels for n in range(5)))
    approve_at(database, IN_TIME)

    content = build(database)

    assert texts(content.moved) == [f"Decided: decision {n}" for n in range(3)]
    assert texts(content.needs_attention) == ["Blocked: blocker 0", "Blocked: blocker 1"]
    assert texts(content.to_decide) == ["Open question from Ana Lima: question 0"]
    assert content.left_out == {"moved": 2, "needs_attention": 3, "to_decide": 4}


def test_the_order_is_fixed_and_does_not_depend_on_the_order_of_approval(database: Path) -> None:
    add_messages(
        database,
        ("request", "Please water the beans."),
        ("blocker", "The hose is broken."),
        ("decision", "We plant beans."),
    )
    add_meeting(database)
    approve_at(database, IN_TIME, *range(7, 0, -1))

    content = build(database)

    assert [item.kind for item in content.moved] == ["signal", "decision", "action"]
    assert "2026-03-05" in content.moved[2].text, "the nearest due date is the first action"
    assert [item.kind for item in content.needs_attention] == ["signal", "risk"]
    assert content.left_out == {"moved": 1, "needs_attention": 1, "to_decide": 0}
    assert build(database) == content


def candidate(payload: Any, start: int = 0, end: int = 5, minute: int = 0) -> Any:
    return digest._Candidate(1, payload, "s", start, end, CUTOFF + timedelta(minutes=minute))


def risk_payload(severity: str) -> RiskPayload:
    return RiskPayload(
        description="x",
        affected_area="x",
        severity=severity,
        severity_reason="x",
        owner="x",
        owner_named=False,
        speaker="x",
        confidence="low",
    )


def action_payload(due_date: str, owner: str = "Bo Chen") -> ActionPayload:
    return ActionPayload(
        description="Buy seeds",
        owner=owner,
        due_date=due_date,
        due_text=None,
        speaker="x",
        confidence="low",
    )


def test_risks_rank_by_severity_and_actions_by_due_date() -> None:
    severities = ["UNSPECIFIED", "medium", "high"]
    risks = [candidate(risk_payload(value), minute=n) for n, value in enumerate(severities)]
    dates = ["UNSPECIFIED", "2026-04-01", "2026-03-05"]
    actions = [candidate(action_payload(value), minute=n) for n, value in enumerate(dates)]

    assert [r.payload.severity for r in sorted(risks, key=digest._rank)] == severities[::-1]
    assert [a.payload.due_date for a in sorted(actions, key=digest._rank)] == dates[::-1]


def test_one_quote_is_shown_only_once(database: Path) -> None:
    """The model may report the same words as a decision and as a risk."""
    words = {"segment": 8, "quote": "If the pump fails we lose every seedling."}
    accepted = PATHS | {"description": "Accept that the pump fails", "evidence": words}
    script = answer(decisions=[accepted], risks=[PUMP])
    metadata = METADATA | {"channel_id": "beds"}
    ingest_meeting(database, as_text(json.dumps(metadata)), as_text(TRANSCRIPT))
    process_source(database, metadata["source_id"], ScriptedClient(script), SETTINGS)
    approve_at(database, IN_TIME)

    content = build(database)

    assert [item.kind for item in shown(content)] == ["risk"]
    assert content.left_out == {"moved": 1, "needs_attention": 0, "to_decide": 0}


def test_overlapping_quotes_are_recognized_by_their_position() -> None:
    first = candidate(None, 10, 20)

    assert digest._quotes_overlap(first, candidate(None, 19, 30))
    assert digest._quotes_overlap(first, candidate(None, 12, 13))
    assert not digest._quotes_overlap(first, candidate(None, 20, 30))


def test_agreed_work_is_never_worded_as_finished() -> None:
    open_action = digest.describe(action_payload("UNSPECIFIED", "UNSPECIFIED"))
    decision = DecisionPayload(
        description="Use gravel",
        stated_by="x",
        rationale="x",
        alternatives=[],
        confidence="low",
    )

    assert open_action == "Agreed: Buy seeds (owner: nobody named; due: no date named)"
    assert digest.describe(decision) == "Decided: Use gravel"
    assert digest.describe(risk_payload("UNSPECIFIED")).startswith("Risk (severity not stated)")


def test_a_long_message_is_shortened_but_cited_in_full(database: Path) -> None:
    text = "Which seeds? " + "x" * 900
    add_messages(database, ("question", text))
    approve_at(database, IN_TIME)

    [item] = build(database).to_decide

    assert len(item.text) < 350
    assert item.text.endswith("…")
    assert item.evidence[0].quote == text


def test_a_reviewers_correction_is_shown_as_such(database: Path) -> None:
    add_meeting(database)
    edit_proposal(database, COMPOST_ID, edit(owner="Ana Lima"))
    approve_at(database, IN_TIME, COMPOST_ID)

    [item] = build(database).moved

    assert "owner: Ana Lima" in item.text
    assert (item.revision, item.human_corrected_fields) == (2, ["owner"])


# --- Approval -------------------------------------------------------------------------------------


def test_only_currently_approved_records_count(database: Path) -> None:
    add_meeting(database)
    reject(database, FENCE_ID, rejection_of(get_proposal(database, FENCE_ID)))
    approve_at(database, IN_TIME, COMPOST_ID, DECISION_ID)
    assert [item.proposal_id for item in shown(build(database))] == [DECISION_ID, COMPOST_ID]

    # An edit or a rejection after the approval takes it back.
    edit_proposal(database, COMPOST_ID, edit(owner="Dan Hill"))
    reject(database, DECISION_ID, rejection_of(get_proposal(database, DECISION_ID)))

    assert shown(build(database)) == []


@pytest.mark.parametrize(
    ("approved_at", "counts"),
    [
        (f"{DAY}T18:29:59+00:00", True),
        (f"{DAY}T18:30:00+00:00", True),
        (f"{DAY}T18:30:01+00:00", False),
        ("2026-03-05T09:00:00+00:00", False),
        # The same instants, written with another offset.
        ("2026-03-05T00:00:00+05:30", True),
        ("2026-03-05T00:00:01+05:30", False),
    ],
)
def test_an_approval_after_the_cutoff_is_too_late(
    database: Path, approved_at: str, counts: bool
) -> None:
    add_meeting(database)
    approve_at(database, approved_at, DECISION_ID)

    assert bool(shown(build(database))) is counts


def test_an_earlier_approval_of_the_same_wording_does_not_count(database: Path) -> None:
    """Edited and changed back, a record looks as before, but its approval came too late."""
    add_meeting(database)
    approve_at(database, IN_TIME, COMPOST_ID)
    edit_proposal(database, COMPOST_ID, edit(owner="Dan Hill"))
    edit_proposal(database, COMPOST_ID, edit(2, owner="Bo Chen"))
    first, *_, last = get_proposal(database, COMPOST_ID).revisions
    assert first.payload == last.payload
    approve_at(database, f"{DAY}T18:30:01+00:00", COMPOST_ID)

    assert shown(build(database)) == []


# --- Time and channel -----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sent_at", "counts"),
    [
        ("2026-03-03T23:59:59+00:00", False),
        ("2026-03-04T00:00:00+00:00", True),
        ("2026-03-04T18:30:00+00:00", True),
        ("2026-03-04T18:30:00.500000+00:00", False),
        ("2026-03-04T18:30:01+00:00", False),
        ("2026-03-04T23:30:00+05:00", True),
        ("2026-03-04T04:59:59+05:00", False),
    ],
)
def test_messages_count_from_local_midnight_to_the_cutoff(
    database: Path, sent_at: str, counts: bool
) -> None:
    raw = message(1, "beds", "Which seeds?", timestamp=sent_at)
    add_messages(database, ("question", "Which seeds?"), messages=[raw])
    approve_at(database, IN_TIME)

    assert bool(shown(build(database))) is counts


@pytest.mark.parametrize(
    ("timezone", "sent_at", "counts"),
    [
        # 18:30 on 4 March in Kolkata is 13:00 in London. The day began at 18:30 UTC on 3 March.
        ("Asia/Kolkata", "2026-03-03T18:29:59+00:00", False),
        ("Asia/Kolkata", "2026-03-03T18:30:00+00:00", True),
        ("Asia/Kolkata", "2026-03-04T13:00:00+00:00", True),
        ("Asia/Kolkata", "2026-03-04T13:00:01+00:00", False),
        ("America/New_York", "2026-03-04T04:59:59+00:00", False),
        ("America/New_York", "2026-03-04T05:00:00+00:00", True),
    ],
)
def test_the_day_follows_the_configured_timezone(
    database: Path, timezone: str, sent_at: str, counts: bool
) -> None:
    raw = message(1, "beds", "Which seeds?", timestamp=sent_at)
    add_messages(database, ("question", "Which seeds?"), messages=[raw])
    approve_at(database, "2026-03-04T10:00:00+00:00")
    zone = ZoneInfo(timezone)
    cutoff = datetime(2026, 3, 4, 18, 30, tzinfo=zone)

    assert bool(shown(build(database, cutoff, timezone=zone))) is counts


def test_a_day_with_a_clock_change_still_starts_at_local_midnight() -> None:
    window = Window.until(datetime.fromisoformat("2026-03-29T17:00:00+00:00"), LONDON)

    assert window.local_date.isoformat() == "2026-03-29"
    assert window.start.isoformat() == "2026-03-29T00:00:00+00:00"
    assert window.cutoff.isoformat() == "2026-03-29T18:00:00+01:00"


@pytest.mark.parametrize(
    ("started_at", "counts"),
    [
        ("2026-03-04T18:29:00+00:00", True),  # it lasts one minute
        ("2026-03-04T18:29:01+00:00", False),
        ("2026-03-04T19:00:00+00:00", False),
        ("2026-03-03T23:59:00+00:00", True),  # ends at midnight, so it belongs to the new day
        ("2026-03-03T23:58:59+00:00", False),
    ],
)
def test_a_meeting_counts_on_the_day_it_ended(
    database: Path, started_at: str, counts: bool
) -> None:
    add_meeting(database, started_at=started_at)
    approve_at(database, IN_TIME, DECISION_ID)

    assert bool(shown(build(database))) is counts


def test_nothing_comes_from_another_channel(database: Path) -> None:
    add_meeting(database, channel_id="tools")
    raw = [
        message(1, "beds", "Which seeds?", timestamp=f"{DAY}T09:00:00Z"),
        message(2, "tools", "Which mower?", timestamp=f"{DAY}T09:00:00Z"),
    ]
    add_messages(database, ("question", "Which seeds?"), ("question", "Which mower?"), messages=raw)
    approve_at(database, IN_TIME)

    beds, tools = build(database), build(database, channel_id="tools")

    assert texts(shown(beds)) == ["Open question from Ana Lima: Which seeds?"]
    assert "tools" not in beds.model_dump_json()
    assert len(tools.moved) == 3
    assert "seeds" not in tools.model_dump_json()
    assert shown(build(database, channel_id="dm-ana-bo")) == []


def test_a_meeting_without_a_channel_is_in_no_digest(database: Path) -> None:
    add_meeting(database, channel_id=None)
    approve_at(database, IN_TIME)

    assert shown(build(database)) == []


# --- Consent and integrity ------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("trigger", "statement"),
    [
        ("sources_no_update", "UPDATE sources SET consent = 0"),
        ("chat_channels_no_update", "UPDATE chat_channels SET consent = 0"),
    ],
)
def test_without_consent_nothing_is_shown(database: Path, trigger: str, statement: str) -> None:
    add_messages(database, ("question", "Which seeds?"))
    approve_at(database, IN_TIME)
    assert shown(build(database))

    tamper(database, trigger, statement)

    assert shown(build(database)) == []


def test_changed_evidence_stops_the_digest(database: Path) -> None:
    add_messages(database, ("question", "Which seeds?"), ("decision", "We plant beans."))
    approve_at(database, IN_TIME)
    tamper(database, "segments_no_update", "UPDATE segments SET text = 'Which seeds? Or not?'")

    with pytest.raises(IntegrityError):
        build(database)


def test_an_approval_of_another_payload_does_not_count(database: Path) -> None:
    add_messages(database, ("question", "Which seeds?"))
    approve_at(database, IN_TIME)
    tamper(database, "reviews_no_update", "UPDATE reviews SET payload_sha256 = 'other'")

    assert shown(build(database)) == []
