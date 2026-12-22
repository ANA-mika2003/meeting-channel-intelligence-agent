"""End-to-end ingestion of the real sample files through the seed command."""

import sys
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

import seed
from app import adapters
from app.adapters import LocalFileSource
from app.chat import read_chat_export
from app.config import load_settings
from app.db import connect, initialize_database
from app.ingestion import ingest_meeting, list_attempts, list_segments, list_sources
from tests.dataset import load_golden, load_meetings, load_segments

opened_files: list[str] | None = None


def _record_opened_files(event: str, arguments: tuple) -> None:
    if event == "open" and opened_files is not None:
        opened_files.append(Path(str(arguments[0])).name)


# Python reports every file it opens to audit hooks, whichever function opened it.
sys.addaudithook(_record_opened_files)


@contextmanager
def recording_opened_files() -> Iterator[list[str]]:
    global opened_files
    opened_files = []
    try:
        yield opened_files
    finally:
        opened_files = None


@pytest.fixture
def database(tmp_path: Path) -> Path:
    return tmp_path / "seed.db"


def stored_rows(database: Path) -> list[tuple]:
    with connect(database) as connection:
        return [
            tuple(row)
            for table in ("sources", "segments")
            for row in connection.execute(f"SELECT * FROM {table} ORDER BY 1")  # noqa: S608
        ]


def test_sample_meetings_have_the_expected_outcomes(database: Path) -> None:
    results = seed.seed_meetings(database, seed.MEETINGS_FOLDER)

    outcomes = {result.source_id: result.outcome.value for result in results}
    assert outcomes == load_golden()["expected_ingestion"]


def test_valid_meetings_are_stored_exactly_as_written(database: Path) -> None:
    seed.seed_meetings(database, seed.MEETINGS_FOLDER)

    stored = {source.source_id: source for source in list_sources(database, limit=10).items}
    assert {key: source.segment_count for key, source in stored.items()} == {
        "mtg-2026-12-07-sprint-planning": 108,
        "mtg-2026-12-09-client-status": 90,
    }
    for source_id, source in stored.items():
        assert source.channel_id == load_meetings()[source_id]["channel_id"]
        assert source.started_at == load_meetings()[source_id]["started_at"]
        # load_segments() is a separate parser that only the tests use.
        expected = [(s.timestamp, s.speaker, s.text) for s in load_segments(source_id).values()]
        actual = list_segments(database, source_id, limit=200).items
        assert [(s.timestamp, s.speaker, s.text) for s in actual] == expected
        assert [s.ordinal for s in actual] == list(range(1, len(expected) + 1))


def test_seeding_never_opens_the_refused_transcript_or_the_labels(
    database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*_: object, **__: object) -> None:
        raise AssertionError("ingestion must not use a model")

    monkeypatch.setattr(adapters.genai, "Client", forbidden)
    monkeypatch.setattr(adapters, "create_llm_client", forbidden)

    with recording_opened_files() as opened:
        seed.seed_meetings(database, seed.MEETINGS_FOLDER)

    assert "mtg-2026-12-10-team-retrospective.json" in opened, "the recorder works"
    assert "mtg-2026-12-07-sprint-planning.txt" in opened
    assert "mtg-2026-12-10-team-retrospective.txt" not in opened
    assert "golden.json" not in opened


def test_nothing_from_refused_or_malformed_meetings_reaches_the_database(database: Path) -> None:
    seed.seed_meetings(database, seed.MEETINGS_FOLDER)

    content = database.read_bytes()
    assert b"duplicate booking fix ready for review" in content, "stored text is visible this way"
    for phrase in (b"sinking ship", b"Harbor team retrospective", b"laminated", b"Depot training"):
        assert phrase not in content


def test_seeding_again_changes_no_stored_row(database: Path) -> None:
    first = seed.seed_meetings(database, seed.MEETINGS_FOLDER)
    before = stored_rows(database)

    second = seed.seed_meetings(database, seed.MEETINGS_FOLDER)

    assert stored_rows(database) == before
    assert [result.outcome.value for result in first].count("accepted") == 2
    assert [result.outcome.value for result in second].count("duplicate") == 2
    assert len(list_attempts(database, limit=100).items) == 8


def test_seed_command_reports_every_outcome(
    database: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(database))

    assert seed.main([]) == 0

    output = capsys.readouterr().out
    for expected in (
        "108 segments",
        "90 segments",
        "refused_without_consent",
        "line 18",
        "4 new sample",
    ):
        assert expected in output


def test_seed_command_fails_when_nothing_can_be_stored(
    database: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("DATABASE_PATH", str(database))
    monkeypatch.setattr(seed, "MEETINGS_FOLDER", tmp_path / "empty")

    assert seed.main([]) == 1


# --- The command ----------------------------------------------------------------------------------


@pytest.fixture
def configured(database: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    settings = load_settings(environ={"DATABASE_PATH": str(database)}, env_file=None)
    monkeypatch.setattr(seed, "load_settings", lambda: settings)
    return database


def test_the_command_can_be_repeated_and_says_what_is_missing(
    configured: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    assert seed.main([]) == 0
    first = capsys.readouterr().out
    stored = stored_rows(configured)

    assert seed.main([]) == 0

    assert stored_rows(configured) == stored
    assert "4 new sample items" in first
    assert "0 new sample items" in capsys.readouterr().out
    assert "nothing has been extracted" in first
    assert "The chat is not stored" in first
    with connect(configured) as connection:
        for table in ("proposals", "extraction_runs", "chat_messages"):
            query = f"SELECT count(*) FROM {table}"  # noqa: S608
            assert connection.execute(query).fetchone()[0] == 0, table


NOW = datetime(2027, 1, 5, 14, 30, tzinfo=ZoneInfo("Asia/Kolkata"))


def test_demo_day_files_are_valid_uploads_of_the_last_hour(tmp_path: Path, database: Path) -> None:
    metadata, transcript, export = seed.write_demo_day_files(seed.DEMO_DAY_TEMPLATES, tmp_path, NOW)
    initialize_database(database)

    meeting = ingest_meeting(database, LocalFileSource(metadata), LocalFileSource(transcript))
    chat = read_chat_export(LocalFileSource(export))

    assert (meeting.outcome, meeting.source_id) == ("accepted", "mtg-2027-01-05-1430-demo")
    times = [
        datetime.fromisoformat(source.started_at)
        for source in list_sources(database, limit=10).items
    ]
    times += [message.timestamp for _, message in chat.messages]
    assert all(NOW - timedelta(hours=1) <= moment <= NOW for moment in times)
    assert (len(chat.messages), chat.excluded_channels) == (7, 1), "without the direct message"


def test_demo_day_files_change_nothing_in_the_application(
    configured: Path,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(seed, "DEMO_DAY_FOLDER", tmp_path / "demo")

    assert seed.main(["--demo-day"]) == 0

    assert not configured.exists()
    assert "not stored in the application" in capsys.readouterr().out
    assert len(list((tmp_path / "demo").iterdir())) == 3
