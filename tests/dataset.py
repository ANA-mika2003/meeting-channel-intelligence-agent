"""Read-only access to the synthetic dataset, for tests and (later) evaluation only."""

import json
import re
from functools import cache
from pathlib import Path
from typing import Any, NamedTuple

DATA_DIR = Path(__file__).resolve().parent.parent / "data"
SEGMENT_PATTERN = re.compile(r"\[(\d{2}):([0-5]\d):([0-5]\d)\] ([^:]+): (\S.*)")


class Segment(NamedTuple):
    """One spoken turn. ``timestamp`` is the HH:MM:SS offset from the start of the meeting."""

    timestamp: str
    offset_seconds: int
    speaker: str
    text: str


@cache
def load_meetings() -> dict[str, dict[str, Any]]:
    """Return every meeting's metadata, keyed by source ID."""
    files = (DATA_DIR / "meetings").glob("*.json")
    records = [json.loads(path.read_text(encoding="utf-8")) for path in files]
    return {record["source_id"]: record for record in records}


def read_transcript_lines(source_id: str) -> list[str]:
    path = DATA_DIR / "meetings" / f"{source_id}.txt"
    return path.read_text(encoding="utf-8").splitlines()


@cache
def load_segments(source_id: str) -> dict[str, Segment]:
    """Return a transcript's segments, keyed by timestamp, in one pass.

    Raises:
        ValueError: a line is unreadable, names an unknown speaker or is out of order.
    """
    speakers = {person["name"] for person in load_meetings()[source_id]["participants"]}
    segments: dict[str, Segment] = {}
    previous_offset = -1
    for number, line in enumerate(read_transcript_lines(source_id), start=1):
        match = SEGMENT_PATTERN.fullmatch(line)
        if match is None:
            raise ValueError(f"{source_id} line {number}: not '[HH:MM:SS] Speaker: text'")
        hours, minutes, seconds, speaker, text = match.groups()
        if speaker not in speakers:
            raise ValueError(f"{source_id} line {number}: speaker is not a listed participant")
        offset = int(hours) * 3600 + int(minutes) * 60 + int(seconds)
        if offset <= previous_offset:
            raise ValueError(f"{source_id} line {number}: timestamp does not increase")
        previous_offset = offset
        timestamp = f"{hours}:{minutes}:{seconds}"
        segments[timestamp] = Segment(timestamp, offset, speaker, text)
    return segments


@cache
def load_chat() -> dict[str, Any]:
    """Return the raw chat export."""
    path = DATA_DIR / "chat" / "harbor-workspace-export.json"
    return json.loads(path.read_text(encoding="utf-8"))


@cache
def messages_by_id() -> dict[str, dict[str, Any]]:
    return {message["message_id"]: message for message in load_chat()["messages"]}


@cache
def channels_by_id() -> dict[str, dict[str, Any]]:
    return {channel["channel_id"]: channel for channel in load_chat()["channels"]}


@cache
def load_golden() -> dict[str, Any]:
    """Return the golden reference labels. Application code must never read them."""
    return json.loads((DATA_DIR / "golden.json").read_text(encoding="utf-8"))
