"""Check that this Python build's SQLite supports what the planned design relies on."""

import sqlite3
from collections.abc import Iterator

import pytest


@pytest.fixture
def connection() -> Iterator[sqlite3.Connection]:
    db = sqlite3.connect(":memory:")
    yield db
    db.close()


def test_foreign_keys_are_enforced_once_enabled(connection: sqlite3.Connection) -> None:
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("CREATE TABLE parent (id INTEGER PRIMARY KEY)")
    connection.execute("CREATE TABLE child (parent_id INTEGER NOT NULL REFERENCES parent(id))")

    with pytest.raises(sqlite3.IntegrityError, match="FOREIGN KEY"):
        connection.execute("INSERT INTO child VALUES (?)", (999,))


def test_unique_violation_rolls_back_the_whole_transaction(connection: sqlite3.Connection) -> None:
    connection.execute("CREATE TABLE write_log (idempotency_key TEXT NOT NULL UNIQUE)")

    with pytest.raises(sqlite3.IntegrityError, match="UNIQUE"), connection:
        connection.execute("INSERT INTO write_log VALUES (?)", ("same-key",))
        connection.execute("INSERT INTO write_log VALUES (?)", ("same-key",))

    assert connection.execute("SELECT count(*) FROM write_log").fetchone() == (0,)


def test_fts5_matches_and_bm25_ranks_the_more_relevant_row_first(
    connection: sqlite3.Connection,
) -> None:
    connection.execute("CREATE VIRTUAL TABLE notes USING fts5(body)")
    connection.executemany(
        "INSERT INTO notes (rowid, body) VALUES (?, ?)",
        [
            (1, "The garden needs water, and later we might discuss the library and the weather."),
            (2, "Library opening hours: the library opens at nine."),
            (3, "Nothing relevant here."),
        ],
    )

    rows = connection.execute(
        "SELECT rowid, bm25(notes) FROM notes WHERE notes MATCH ? ORDER BY bm25(notes)",
        ("library",),
    ).fetchall()

    assert [row_id for row_id, _ in rows] == [2, 1]
    assert rows[0][1] < rows[1][1]  # SQLite's bm25() returns lower values for better matches.
