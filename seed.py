"""Load the sample meetings through the real ingestion service, and fill the mock tracker.

Safe to run again: sources that are already stored are reported as duplicates and stay unchanged.
The sample data deliberately includes a meeting without consent and a malformed one, so a refusal
and a rejection are part of a normal run. Nothing here calls the model or invents its results, and
the last lines say what still needs it.

    uv run python seed.py              store the sample data
    uv run python seed.py --demo-day   only write files with today's date, ready to be uploaded
"""

import argparse
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from app.adapters import LocalFileSource, MockTracker
from app.config import PROJECT_ROOT, ConfigurationError, Settings, load_settings
from app.db import connect, initialize_database, transaction
from app.ingestion import ingest_meeting
from app.schemas import IngestionOutcome, IngestionResult

MEETINGS_FOLDER = PROJECT_ROOT / "data" / "meetings"
TRACKER_ITEMS = PROJECT_ROOT / "data" / "tracker" / "items.json"
CHAT_EXPORT = PROJECT_ROOT / "data" / "chat" / "harbor-workspace-export.json"
DEMO_DAY_TEMPLATES = PROJECT_ROOT / "data" / "demo_day"
DEMO_DAY_FOLDER = PROJECT_ROOT / "var" / "demo-day"


def seed_meetings(database_path: Path, folder: Path) -> list[IngestionResult]:
    """Ingest every ``<name>.json`` and ``<name>.txt`` pair in a folder, in name order."""
    initialize_database(database_path)
    return [
        ingest_meeting(
            database_path,
            LocalFileSource(metadata_path),
            LocalFileSource(metadata_path.with_suffix(".txt")),
        )
        for metadata_path in sorted(folder.glob("*.json"))
    ]


def seed_tracker(database_path: Path, items_path: Path) -> int:
    """Put untidy items from other people into the mock tracker, once. Returns how many are new."""
    items = json.loads(items_path.read_text(encoding="utf-8"))
    with connect(database_path) as connection, transaction(connection):
        return MockTracker(connection).seed(items)


def write_demo_day_files(templates: Path, folder: Path, now: datetime) -> list[Path]:
    """Write a short synthetic meeting and chat whose times lie within the last hour.

    A digest covers one day and counts approvals when they are given, so a demonstration needs
    sources of the same day. The files contain no results: they are uploaded, processed by the real
    model and reviewed like any other. The time in the IDs keeps two sets apart.
    """
    stamp = f"{now:%Y-%m-%d-%H%M}"

    def before(minutes: int) -> str:
        return (now - timedelta(minutes=minutes)).isoformat(timespec="seconds")

    def read(name: str) -> dict[str, Any]:
        return json.loads((templates / name).read_text(encoding="utf-8"))

    common = {"timezone": str(now.tzinfo)}
    meeting = read("meeting.json") | common | {"source_id": f"mtg-{stamp}-demo"}
    meeting["started_at"] = before(meeting.pop("minutes_ago"))
    chat = read("chat.json") | common | {"source_id": f"chat-{stamp}-demo"}
    chat["exported_at"] = before(0)
    main_channel = chat["channels"][0]["channel_id"]
    chat["messages"] = [
        {
            "message_id": f"demo-{stamp}-{entry['number']:02}",
            "channel_id": entry.get("channel_id", main_channel),
            "thread_id": None,
            "author": entry["author"],
            "timestamp": before(entry["minutes_ago"]),
            "text": entry["text"],
        }
        for entry in chat["messages"]
    ]
    contents = {
        "meeting.json": json.dumps(meeting, ensure_ascii=False, indent=2),
        "meeting.txt": (templates / "meeting.txt").read_text(encoding="utf-8"),
        "chat.json": json.dumps(chat, ensure_ascii=False, indent=2),
    }
    folder.mkdir(parents=True, exist_ok=True)
    for name, text in contents.items():
        (folder / name).write_text(text, encoding="utf-8", newline="\n")
    return [folder / name for name in contents]


def main(arguments: list[str] | None = None) -> int:
    """Run one of the two commands above. Returns the exit code."""
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--demo-day", action="store_true", help="write files with today's date")
    options = parser.parse_args(arguments)
    try:
        settings = load_settings()
    except ConfigurationError as error:
        print(error)
        return 1
    if options.demo_day:
        return _write_demo_day(settings)
    return _seed(settings)


def _write_demo_day(settings: Settings) -> int:
    now = datetime.now(settings.app_timezone)
    paths = write_demo_day_files(DEMO_DAY_TEMPLATES, DEMO_DAY_FOLDER, now)
    print("Written, but not stored in the application:", *paths, sep="\n  ")
    if now.hour < 1:
        print("It is just after midnight, so these events belong to yesterday's digest.")
    print("Upload them on the page Sources. Both need the model. Then review and approve.")
    return 0


def _seed(settings: Settings) -> int:
    """Seed the configured database and print one line per meeting."""
    results = seed_meetings(settings.database_path, MEETINGS_FOLDER)
    for result in results:
        segments = "" if result.segment_count is None else f"{result.segment_count} segments, "
        print(
            f"{result.outcome:<25} {result.source_id or '(no valid ID)'}: {segments}{result.reason}"
        )

    outcomes = {result.outcome for result in results}
    if IngestionOutcome.REJECTED_CONFLICT in outcomes:
        print(
            "The database holds a different version of a sample meeting. Use a new database file."
        )
        return 1
    if not outcomes & {IngestionOutcome.ACCEPTED, IngestionOutcome.DUPLICATE}:
        print(f"No meeting could be stored from {MEETINGS_FOLDER}.")
        return 1
    print(f"Mock tracker: {seed_tracker(settings.database_path, TRACKER_ITEMS)} new sample items")
    print(f"Database ready: {settings.database_path}")
    print(
        "\nNot done, because it needs the model and a Gemini API key:\n"
        "  - The meetings are stored, but nothing has been extracted from them yet.\n"
        "  - The chat is not stored, because every message has to be classified first:\n"
        f"    {CHAT_EXPORT}\n"
        "Start the application with: uv run python run.py. Then use the page Sources."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
