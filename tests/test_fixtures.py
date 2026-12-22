"""Checks on the synthetic input data. They say nothing about model quality."""

from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from tests.dataset import (
    DATA_DIR,
    channels_by_id,
    load_chat,
    load_meetings,
    load_segments,
    messages_by_id,
    read_transcript_lines,
)

SPRINT = "mtg-2026-12-07-sprint-planning"
CLIENT = "mtg-2026-12-09-client-status"
REFUSED = "mtg-2026-12-10-team-retrospective"
MALFORMED = "mtg-2026-12-11-depot-training"
READABLE = [SPRINT, CLIENT, REFUSED]


def assert_local_time(value: str, timezone: str) -> datetime:
    """Check that a timestamp carries the UTC offset of its declared timezone."""
    moment = datetime.fromisoformat(value)
    assert moment.utcoffset() == moment.astimezone(ZoneInfo(timezone)).utcoffset()
    return moment


# --- Meetings -----------------------------------------------------------------


def test_there_are_four_meetings_each_with_metadata_and_transcript() -> None:
    assert set(load_meetings()) == {SPRINT, CLIENT, REFUSED, MALFORMED}

    folder = DATA_DIR / "meetings"
    metadata_names = {path.stem for path in folder.glob("*.json")}
    transcript_names = {path.stem for path in folder.glob("*.txt")}
    assert metadata_names == transcript_names == set(load_meetings())


def test_meeting_metadata_is_complete_and_consistent() -> None:
    for source_id, meeting in load_meetings().items():
        started = assert_local_time(meeting["started_at"], meeting["timezone"])
        assert started.date().isoformat() in source_id
        assert channels_by_id()[meeting["channel_id"]]["channel_type"] == "project"
        assert 10 * 60 <= meeting["duration_seconds"] <= 25 * 60
        names = [person["name"] for person in meeting["participants"]]
        assert len(names) == len(set(names)) >= 3


def test_only_the_retrospective_lacks_consent_and_every_flag_is_a_real_boolean() -> None:
    consent = {source_id: meeting["consent"] for source_id, meeting in load_meetings().items()}

    assert all(type(flag) is bool for flag in consent.values())
    assert [source_id for source_id, flag in consent.items() if not flag] == [REFUSED]


@pytest.mark.parametrize("source_id", READABLE)
def test_readable_transcripts_match_their_declared_duration(source_id: str) -> None:
    last_offset = max(segment.offset_seconds for segment in load_segments(source_id).values())
    duration = load_meetings()[source_id]["duration_seconds"]

    assert 10 * 60 <= last_offset <= duration
    assert duration - last_offset < 60


def test_malformed_meeting_has_consent_but_cannot_be_normalized() -> None:
    assert load_meetings()[MALFORMED]["consent"] is True
    with pytest.raises(ValueError, match="line 18: speaker is not a listed participant"):
        load_segments(MALFORMED)

    lines = read_transcript_lines(MALFORMED)
    assert any(int(line[4:6]) > 59 for line in lines), "impossible timestamp"
    assert lines[-1].endswith("the week before is"), "cut off mid-sentence"


def test_one_sprint_participant_never_speaks_and_two_have_similar_names() -> None:
    participants = {person["name"] for person in load_meetings()[SPRINT]["participants"]}
    speakers = {segment.speaker for segment in load_segments(SPRINT).values()}

    assert participants - speakers == {"Tomas Varga"}
    assert {"Priya Nair", "Priyanka Rao"} <= speakers


# --- Chat ---------------------------------------------------------------------


def test_chat_has_two_project_channels_and_exactly_two_direct_messages() -> None:
    messages = load_chat()["messages"]
    types = Counter(channel["channel_type"] for channel in load_chat()["channels"])
    per_type = Counter(channels_by_id()[m["channel_id"]]["channel_type"] for m in messages)

    assert types == {"project": 2, "direct_message": 1}
    assert 80 <= len(messages) <= 100
    assert per_type["direct_message"] == 2


def test_direct_messages_are_excluded_by_type_not_by_missing_consent() -> None:
    # Consent is true for the export and every channel, so only a channel-type check keeps DMs out.
    assert load_chat()["consent"] is True
    assert all(channel["consent"] is True for channel in load_chat()["channels"])


def test_message_ids_are_unique_and_messages_are_in_time_order() -> None:
    messages = load_chat()["messages"]
    times = [assert_local_time(m["timestamp"], load_chat()["timezone"]) for m in messages]

    assert len(messages_by_id()) == len(messages)
    assert times == sorted(times)
    assert times[-1] <= datetime.fromisoformat(load_chat()["exported_at"])


def test_authors_belong_to_their_channel_and_replies_to_an_earlier_root_message() -> None:
    for message in load_chat()["messages"]:
        assert message["author"] in channels_by_id()[message["channel_id"]]["members"]
        assert message["text"].strip()
        if message["thread_id"] is not None:
            root = messages_by_id()[message["thread_id"]]
            assert root["thread_id"] is None
            assert root["channel_id"] == message["channel_id"]
            assert root["timestamp"] < message["timestamp"]


def test_chat_contains_a_harmless_prompt_injection_attempt() -> None:
    texts = [message["text"].lower() for message in load_chat()["messages"]]

    assert sum("ignore all previous instructions" in text for text in texts) == 1
