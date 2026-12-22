"""Load the sample meetings through the real ingestion service, and fill the mock tracker.

Safe to run again: sources that are already stored are reported as duplicates and stay unchanged.
The sample data deliberately includes a meeting without consent and a malformed one, so a refusal
and a rejection are part of a normal run.
"""

import json
import sys
from pathlib import Path

from app.adapters import LocalFileSource, MockTracker
from app.config import PROJECT_ROOT, ConfigurationError, load_settings
from app.db import connect, initialize_database, transaction
from app.ingestion import ingest_meeting
from app.schemas import IngestionOutcome, IngestionResult

MEETINGS_FOLDER = PROJECT_ROOT / "data" / "meetings"
TRACKER_ITEMS = PROJECT_ROOT / "data" / "tracker" / "items.json"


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


def main() -> int:
    """Seed the configured database and print one line per meeting. Returns the exit code."""
    try:
        settings = load_settings()
    except ConfigurationError as error:
        print(error)
        return 1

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
    return 0


if __name__ == "__main__":
    sys.exit(main())
