"""Chat ingestion policy: consent, exclusion of direct messages, validation and storage."""

import copy
import io
import json
import sqlite3
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from app.adapters import StreamSource
from app.chat import ParsedChat, read_chat_export, register_chat
from app.db import connect, initialize_database
from app.ingestion import IngestionStoppedError, list_sources
from app.proposals import WrongSourceTypeError, process_source
from app.schemas import IngestionOutcome
from tests.fakes import FakeLLMClient
from tests.test_proposals import SETTINGS

PRIVATE_TEXT = "Between us, I will resign in spring."
UNCONSENTED_TEXT = "We never agreed to be recorded."


def message(number: int, channel: str, text: str, **changes: Any) -> dict[str, Any]:
    return {
        "message_id": f"m-{number:03}",
        "channel_id": channel,
        "thread_id": None,
        "author": "Ana Lima",
        "timestamp": f"2026-03-02T09:{number:02}:00+00:00",
        "text": text,
    } | changes


def channel(channel_id: str, **changes: Any) -> dict[str, Any]:
    return {
        "channel_id": channel_id,
        "name": channel_id,
        "channel_type": "project",
        "consent": True,
        "members": ["Ana Lima", "Bo Chen"],
    } | changes


def make_export(**changes: Any) -> dict[str, Any]:
    """A small export that has nothing to do with the sample data."""
    export = {
        "source_id": "garden-chat-01",
        "source_type": "chat_export",
        "exported_at": "2026-03-02T18:00:00+00:00",
        "timezone": "Europe/London",
        "consent": True,
        "channels": [
            channel("tools"),
            channel("beds"),
            channel("dm-ana-bo", channel_type="direct_message"),
            channel("visitors", consent=False),
        ],
        "messages": [
            message(1, "tools", "The mower is broken, so nobody can cut the grass."),
            message(2, "dm-ana-bo", PRIVATE_TEXT),
            message(3, "beds", "We will plant beans in bed four."),
            message(4, "tools", "Can you order a new blade?", thread_id="m-001", author="Bo Chen"),
            message(5, "visitors", UNCONSENTED_TEXT),
            message(6, "beds", "Lovely weather today!"),
        ],
    }
    return copy.deepcopy(export | changes)


def as_source(content: object) -> StreamSource:
    raw = content if isinstance(content, bytes) else json.dumps(content).encode()
    return StreamSource(io.BytesIO(raw))


def read(content: object) -> ParsedChat:
    return read_chat_export(as_source(content))


def stopped_by(content: object) -> IngestionStoppedError:
    with pytest.raises(IngestionStoppedError) as caught:
        read(content)
    return caught.value


def ids(chat: ParsedChat) -> list[str]:
    return [item.message_id for _, item in chat.messages]


def everything_stored(path: Path) -> str:
    """The whole database as text, including the full-text index."""
    with connect(path) as connection:
        return "\n".join(connection.iterdump())


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "app.db"
    initialize_database(path)
    return path


# --- Consent and exclusion ----------------------------------------------------------------------


def test_only_messages_of_consented_project_channels_remain() -> None:
    chat = read(make_export())

    assert ids(chat) == ["m-003", "m-006", "m-001", "m-004"], "by channel, then by time"
    assert [number for number, _ in chat.messages] == [1, 2, 3, 4]
    assert {item.channel_id for item in chat.channels} == {"tools", "beds"}
    assert chat.excluded_channels == 2


@pytest.mark.parametrize("consent", [False, None, "true", "yes", 1, 1.0, [True], {}])
def test_an_export_without_boolean_true_consent_is_refused(consent: object) -> None:
    assert stopped_by(make_export(consent=consent)).outcome is (
        IngestionOutcome.REFUSED_WITHOUT_CONSENT
    )


def test_missing_export_consent_is_reported_before_anything_else() -> None:
    export = make_export(channels="nonsense", messages=5)
    del export["consent"]

    assert stopped_by(export).outcome is IngestionOutcome.REFUSED_WITHOUT_CONSENT


@pytest.mark.parametrize("consent", [False, None, "true", 1, 1.0])
def test_a_channel_without_boolean_true_consent_is_excluded(consent: object) -> None:
    export = make_export()
    export["channels"][0]["consent"] = consent

    assert ids(read(export)) == ["m-003", "m-006"]


def test_missing_channel_consent_excludes_the_channel() -> None:
    export = make_export()
    del export["channels"][0]["consent"]

    assert ids(read(export)) == ["m-003", "m-006"]


def test_a_second_consent_key_cannot_override_the_first() -> None:
    text = json.dumps(make_export())
    smuggled = text.replace('"consent": false', '"consent": false, "consent": true')

    assert stopped_by(smuggled.encode()).outcome is IngestionOutcome.REJECTED_INVALID_METADATA


def test_consent_in_a_direct_message_channel_changes_nothing() -> None:
    export = make_export()
    assert export["channels"][2]["consent"] is True

    assert "m-002" not in ids(read(export))


def test_an_export_without_any_eligible_channel_is_refused() -> None:
    export = make_export(channels=make_export()["channels"][2:], messages=[])

    assert stopped_by(export).outcome is IngestionOutcome.REFUSED_WITHOUT_CONSENT


@pytest.mark.parametrize(
    "channel_type", ["group_dm", "Direct_Message", "PROJECT", "", None, 1, ["project"], {}]
)
def test_an_unknown_channel_type_rejects_the_whole_export(channel_type: object) -> None:
    export = make_export()
    export["channels"][1]["channel_type"] = channel_type

    assert stopped_by(export).outcome is IngestionOutcome.REJECTED_AS_MALFORMED


def test_excluded_messages_are_not_even_validated() -> None:
    """Looking at their content would already be processing."""
    export = make_export()
    export["messages"][1] = {"channel_id": "dm-ana-bo", "text": 5, "unexpected": True}

    assert ids(read(export)) == ["m-003", "m-006", "m-001", "m-004"]


# --- Validation ---------------------------------------------------------------------------------


def change_message(position: int, **changes: Any) -> Callable[[dict[str, Any]], None]:
    return lambda export: export["messages"][position].update(changes)


@pytest.mark.parametrize(
    "break_it",
    [
        change_message(3, message_id="m-001"),
        change_message(5, message_id="m-003"),
        change_message(3, message_id="m 004"),
        change_message(3, message_id=None),
        change_message(0, channel_id="elsewhere"),
        change_message(0, channel_id=["tools"]),
        change_message(0, timestamp="2026-03-02T09:01:00"),
        change_message(0, timestamp="yesterday"),
        change_message(0, timestamp=1772442060),
        change_message(0, timestamp="2026-03-02T18:00:01+00:00"),
        change_message(0, author="Somebody Else"),
        change_message(0, text="  "),
        change_message(0, text="x" * 4001),
        change_message(0, text=None),
        change_message(0, reactions=3),
        change_message(3, thread_id="m-999"),
        change_message(3, thread_id="m-002"),
        change_message(3, thread_id="m-003"),
        change_message(3, thread_id="m-004"),
        change_message(0, thread_id="m-004"),
        lambda export: export["messages"].append("not an object"),
        lambda export: export["channels"].append(channel("tools")),
        lambda export: export["channels"].append({"channel_type": "project"}),
        lambda export: export["channels"][0].update(members=[]),
        lambda export: export.update(messages={}),
        lambda export: export.update(messages=[]),
        lambda export: export.update(source_type="meeting"),
        lambda export: export.update(source_id="../secret"),
        lambda export: export.update(timezone="Mars/Base"),
        lambda export: export.update(extra=1),
    ],
)
def test_one_problem_rejects_the_whole_export(
    break_it: Callable[[dict[str, Any]], None], database: Path
) -> None:
    export = make_export()
    break_it(export)

    result, chat = register_chat(database, as_source(export))

    assert result.outcome in {
        IngestionOutcome.REJECTED_AS_MALFORMED,
        IngestionOutcome.REJECTED_INVALID_METADATA,
    }
    assert chat is None
    assert list_sources(database, 10).items == []


@pytest.mark.parametrize("content", [b"", b"[]", b"{", b"\xff\xfe", b"[" * 100_000])
def test_a_file_that_is_no_json_object_is_rejected(content: bytes) -> None:
    assert stopped_by(content).outcome is IngestionOutcome.REJECTED_INVALID_METADATA


def test_an_oversized_export_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.chat.MAX_EXPORT_BYTES", 100)

    assert stopped_by(make_export()).outcome is IngestionOutcome.REJECTED_TOO_LARGE


def test_text_is_kept_exactly(database: Path) -> None:
    text = "  Line one\nline two \u2013 caf\u00e9 \U0001f33b "
    export = make_export()
    export["messages"][0]["text"] = text

    assert read(export).messages[2].message.text == text


# --- Storage ------------------------------------------------------------------------------------


def test_registering_stores_the_source_but_no_message(database: Path) -> None:
    result, chat = register_chat(database, as_source(make_export()))

    assert (result.outcome, result.segment_count) == (IngestionOutcome.ACCEPTED, 4)
    assert chat is not None
    [source] = list_sources(database, 10).items
    assert (source.source_type, source.segment_count) == ("chat_export", 4)
    stored = everything_stored(database)
    for raw in make_export()["messages"]:
        assert raw["text"] not in stored
        assert raw["message_id"] not in stored
    for excluded in ("dm-ana-bo", "visitors"):
        assert excluded not in stored


def test_the_same_export_is_stored_once(database: Path) -> None:
    register_chat(database, as_source(make_export()))
    result, chat = register_chat(database, as_source(make_export()))

    assert result.outcome is IngestionOutcome.DUPLICATE
    assert chat is not None, "missing parts may still have to be classified"
    assert len(list_sources(database, 10).items) == 1


def test_direct_messages_have_no_influence_at_all(database: Path) -> None:
    """A changed direct message must not even be noticeable as a different export."""
    register_chat(database, as_source(make_export()))
    export = make_export()
    export["messages"][1]["text"] = "Something else"

    assert register_chat(database, as_source(export))[0].outcome is IngestionOutcome.DUPLICATE


def test_the_same_id_with_other_content_is_a_conflict(database: Path) -> None:
    register_chat(database, as_source(make_export()))
    export = make_export()
    export["messages"][0]["text"] = "The mower works again."

    result, chat = register_chat(database, as_source(export))

    assert result.outcome is IngestionOutcome.REJECTED_CONFLICT
    assert chat is None


def test_a_refusal_is_recorded_without_content(database: Path) -> None:
    register_chat(database, as_source(make_export(consent="true")))

    stored = everything_stored(database)
    assert "refused_without_consent" in stored
    assert "mower" not in stored


def test_a_chat_cannot_be_processed_as_a_meeting(database: Path) -> None:
    register_chat(database, as_source(make_export()))
    client = FakeLLMClient()

    with pytest.raises(WrongSourceTypeError):
        process_source(database, "garden-chat-01", client, SETTINGS)
    assert client.prompts == []


@pytest.mark.parametrize(
    "row",
    [
        ("garden-chat-01", "dm-x", "x", "direct_message", 1),
        ("garden-chat-01", "dm-x", "x", "unknown", 1),
        ("garden-chat-01", "p-x", "x", "project", 0),
    ],
)
def test_the_database_itself_refuses_private_and_unconsented_channels(
    database: Path, row: tuple
) -> None:
    register_chat(database, as_source(make_export()))
    with connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
            connection.execute("INSERT INTO chat_channels VALUES (?, ?, ?, ?, ?)", row)
        for statement in ("UPDATE chat_channels SET name = 'x'", "DELETE FROM chat_channels"):
            with pytest.raises(sqlite3.IntegrityError, match="cannot be"):
                connection.execute(statement)
