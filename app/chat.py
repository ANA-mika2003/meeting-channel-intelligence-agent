"""Chat exports: consent, validation and storage.

An export is one JSON document, so its consent can only be read by opening it. Nothing else in it is
looked at before that. Direct messages and channels without consent are dropped by their channel
alone: their messages are not validated, counted, stored or sent anywhere.
"""

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, NamedTuple

from app.adapters import FileSource
from app.db import connect, transaction
from app.ingestion import (
    IngestionStoppedError,
    find_existing,
    read_consented_json,
    record_attempt,
    utc_now,
    validate,
)
from app.proposals import canonical_json, sha256_text
from app.schemas import (
    ChatChannel,
    ChatExport,
    ChatMessage,
    IngestionOutcome,
    IngestionResult,
)

MAX_EXPORT_BYTES = 2 * 1024 * 1024
MAX_CHANNELS = 200


class NumberedMessage(NamedTuple):
    """A message with its fixed place: by channel, then by time. The numbers start at 1."""

    number: int
    message: ChatMessage


class ParsedChat(NamedTuple):
    """What remains of an export after everything that may not be processed is gone."""

    export: ChatExport
    channels: list[ChatChannel]
    messages: list[NumberedMessage]
    excluded_channels: int


def read_chat_export(document: FileSource) -> ParsedChat:
    """Read an export and return only the messages of project channels with consent.

    Takes O(n log n) time for n messages, because they are sorted. All references are checked with
    dictionaries.

    Raises:
        IngestionStoppedError: consent is missing, or the export breaks the format. As for
            meetings, nothing is repaired and the first problem rejects the whole file.
    """
    raw, source_id = read_consented_json(
        document, MAX_EXPORT_BYTES, "export", "so nothing in the export was processed"
    )
    channels, messages = raw.pop("channels", None), raw.pop("messages", None)
    export = validate(ChatExport, raw, "export", source_id)
    if not isinstance(channels, list) or not isinstance(messages, list):
        raise _invalid(source_id, "channels and messages must be lists")
    if len(channels) > MAX_CHANNELS:
        raise _invalid(source_id, f"there are more than {MAX_CHANNELS} channels")

    known_ids, eligible = _select_channels(channels, source_id)
    if not eligible:
        raise IngestionStoppedError(
            IngestionOutcome.REFUSED_WITHOUT_CONSENT,
            "no project channel has consent, so nothing in the export was processed",
            source_id,
        )
    return ParsedChat(
        export=export,
        channels=list(eligible.values()),
        messages=_read_messages(messages, known_ids, eligible, export),
        excluded_channels=len(known_ids) - len(eligible),
    )


def _select_channels(
    channels: list[Any], source_id: str | None
) -> tuple[set[str], dict[str, ChatChannel]]:
    """Return the IDs of all channels, and those that may be processed.

    A channel type that is not known rejects the export: it could be another kind of private
    conversation. Only type, ID and consent of an excluded channel are looked at.
    """
    known_ids: set[str] = set()
    eligible: dict[str, ChatChannel] = {}
    for position, channel in enumerate(channels, start=1):
        name = f"channel {position}"
        if not isinstance(channel, dict) or not isinstance(channel.get("channel_id"), str):
            raise _invalid(source_id, f"{name}: must be an object with a channel_id")
        channel_id = channel["channel_id"]
        if channel_id in known_ids:
            raise _invalid(source_id, f"{name}: the channel_id is not unique")
        known_ids.add(channel_id)
        if channel.get("channel_type") not in ("project", "direct_message"):
            raise _invalid(source_id, f"{name}: unknown channel_type")
        # `is True` also excludes channels whose consent is 1, "true" or missing.
        if channel["channel_type"] == "project" and channel.get("consent") is True:
            eligible[channel_id] = validate(ChatChannel, channel, name, source_id)
    return known_ids, eligible


def _read_messages(
    messages: list[Any],
    known_ids: set[str],
    eligible: dict[str, ChatChannel],
    export: ChatExport,
) -> list[NumberedMessage]:
    """Validate the messages of eligible channels and put them in a fixed order."""
    members = {channel_id: set(channel.members) for channel_id, channel in eligible.items()}
    accepted: dict[str, ChatMessage] = {}
    for position, raw in enumerate(messages, start=1):
        name = f"message {position}"
        channel_id = raw.get("channel_id") if isinstance(raw, dict) else None
        if not isinstance(channel_id, str) or channel_id not in known_ids:
            raise _invalid(export.source_id, f"{name}: does not belong to a listed channel")
        if channel_id not in eligible:
            continue
        message = validate(ChatMessage, raw, name, export.source_id)
        if message.message_id in accepted:
            raise _invalid(export.source_id, f"{name}: the message_id is not unique")
        if message.author not in members[channel_id]:
            raise _invalid(export.source_id, f"{name}: the author is not a member of the channel")
        if message.timestamp > export.exported_at:
            raise _invalid(export.source_id, f"{name}: the timestamp is after the export")
        accepted[message.message_id] = message
    if not accepted:
        raise _invalid(export.source_id, "no eligible channel contains a message")

    for message in accepted.values():
        first = accepted.get(message.thread_id or message.message_id)
        if (
            first is None
            or first.channel_id != message.channel_id
            or (message.thread_id is not None and first.thread_id is not None)
            or first.timestamp > message.timestamp
        ):
            raise _invalid(
                export.source_id,
                f"message {message.message_id}: thread_id must be the first message of a thread "
                "in the same channel",
            )
    ordered = sorted(accepted.values(), key=lambda m: (m.channel_id, m.timestamp, m.message_id))
    return [NumberedMessage(number, message) for number, message in enumerate(ordered, start=1)]


def _invalid(source_id: str | None, reason: str) -> IngestionStoppedError:
    return IngestionStoppedError(IngestionOutcome.REJECTED_AS_MALFORMED, reason, source_id)


# --- Storage --------------------------------------------------------------------------------------


def register_chat(
    database_path: Path, document: FileSource
) -> tuple[IngestionResult, ParsedChat | None]:
    """Check an export and store its source and channels, but no message.

    Messages are stored only after they are classified, because noise must not be stored. Until
    then they exist in memory only. Returns the parsed export if it may be processed.
    """
    try:
        chat = read_chat_export(document)
    except IngestionStoppedError as stopped:
        with connect(database_path) as connection, transaction(connection):
            result = record_attempt(connection, stopped.source_id, stopped.outcome, stopped.reason)
        return result, None

    export = chat.export
    # Both hashes cover eligible content only, so nothing depends on a direct message.
    content = [message.model_dump(mode="json") for _, message in chat.messages]
    details = [export.model_dump(mode="json"), [c.model_dump(mode="json") for c in chat.channels]]
    content_sha256 = sha256_text(canonical_json(content))
    fingerprint = sha256_text(canonical_json([details, content]))
    count = len(chat.messages)
    with connect(database_path) as connection, transaction(connection):
        if existing := find_existing(connection, export.source_id, content_sha256, fingerprint):
            outcome, reason = existing
            is_duplicate = outcome is IngestionOutcome.DUPLICATE
            result = record_attempt(
                connection, export.source_id, outcome, reason, count if is_duplicate else None
            )
            return result, chat if is_duplicate else None
        if changed := _find_changed_message(connection, chat):
            reason = f"message {changed} is already stored with different content"
            return record_attempt(
                connection, export.source_id, IngestionOutcome.REJECTED_CONFLICT, reason
            ), None
        _insert_source(connection, chat, content_sha256, fingerprint)
        reason = f"stored; channels excluded: {chat.excluded_channels}"
        return record_attempt(
            connection, export.source_id, IngestionOutcome.ACCEPTED, reason, count
        ), chat


def _insert_source(
    connection: sqlite3.Connection, chat: ParsedChat, content_sha256: str, fingerprint: str
) -> None:
    times = [message.timestamp for _, message in chat.messages]
    names = ", ".join(channel.name for channel in chat.channels)
    connection.execute(
        "INSERT INTO sources (source_id, source_type, title, started_at, timezone,"
        " duration_seconds, participants_json, consent, content_sha256, fingerprint,"
        " segment_count, ingested_at) VALUES (?, 'chat_export', ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?)",
        (
            chat.export.source_id,
            f"Chat: {names}"[:200],
            min(times).isoformat(),
            chat.export.timezone,
            max(1, int((max(times) - min(times)).total_seconds())),
            chat.export.consent,
            content_sha256,
            fingerprint,
            len(chat.messages),
            utc_now(),
        ),
    )
    connection.executemany(
        "INSERT INTO chat_channels VALUES (?, ?, ?, ?, ?)",
        (
            (chat.export.source_id, c.channel_id, c.name, c.channel_type, c.consent)
            for c in chat.channels
        ),
    )


def find_stored_messages(
    connection: sqlite3.Connection, chat: ParsedChat
) -> dict[str, tuple[str, str, datetime]]:
    """Return author, text and time of messages stored already, from this or another export."""
    keys = [[message.channel_id, message.message_id] for _, message in chat.messages]
    return {
        row["message_id"]: (row["speaker"], row["text"], datetime.fromisoformat(row["sent_at"]))
        for row in connection.execute(
            "SELECT m.message_id, m.sent_at, s.speaker, s.text"
            " FROM json_each(?) AS k JOIN chat_messages AS m"
            " ON m.channel_id = k.value ->> 0 AND m.message_id = k.value ->> 1"
            " JOIN segments AS s USING (segment_id)",
            (json.dumps(keys),),
        )
    }


def _find_changed_message(connection: sqlite3.Connection, chat: ParsedChat) -> str | None:
    stored = find_stored_messages(connection, chat)
    for _, message in chat.messages:
        content = (message.author, message.text, message.timestamp)
        if stored.get(message.message_id, content) != content:
            return message.message_id
    return None
