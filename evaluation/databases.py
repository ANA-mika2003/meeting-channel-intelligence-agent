"""Keeping the suites from mixing their records in one database.

Runs with ``--database`` continue where an earlier one stopped, so several suites may share a file.
That is only sound if all its records belong to the same data and come from a real model. A search
would otherwise find invented control meetings, and scores would count simulated records.
"""

import json
import sqlite3
from contextlib import closing
from pathlib import Path

from evaluation import digest, questions
from evaluation.control import CONTROL_FOLDER
from evaluation.signals import CHAT_EXPORT
from seed import MEETINGS_FOLDER


def find_conflict(database: Path, suite: str) -> str | None:
    """Return why ``suite`` must not use this existing database, or None. Reads it only."""
    if not database.exists():
        return None
    with closing(sqlite3.connect(f"{database.resolve().as_uri()}?mode=ro", uri=True)) as connection:
        try:
            stored = {row[0] for row in connection.execute("SELECT source_id FROM sources")}
            models = {row[0] for row in connection.execute("SELECT model FROM extraction_runs")}
        except sqlite3.DatabaseError as error:
            return f"it is not a database of this application ({error})"

    if other := sorted(stored - _source_ids(suite)):
        return f"it holds sources of other data: {', '.join(other)}"
    simulated = {digest.STAND_IN} | ({questions.STAND_IN} if suite != "retrieval" else set())
    if any(model.partition("/")[2] in simulated for model in models):
        return "it holds simulated records instead of answers of a real model"
    return None


def _source_ids(suite: str) -> set[str]:
    """The control cases have meetings of their own; all other suites use the sample data."""
    if suite == "control":
        files = [*(CONTROL_FOLDER / "meetings").glob("*.json")]
    else:
        files = [*MEETINGS_FOLDER.glob("*.json"), CHAT_EXPORT]
    return {json.loads(path.read_text(encoding="utf-8"))["source_id"] for path in files}
