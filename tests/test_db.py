import sqlite3
from pathlib import Path

import pytest

from app.db import connect, initialize_database, transaction

SOURCE = {
    "source_id": "mtg-test",
    "source_type": "meeting",
    "title": "Test",
    "started_at": "2026-01-05T10:00:00+00:00",
    "timezone": "UTC",
    "duration_seconds": 60,
    "participants_json": "[]",
    "consent": 1,
    "content_sha256": "a",
    "fingerprint": "b",
    "segment_count": 1,
    "ingested_at": "2026-01-05T11:00:00+00:00",
}


@pytest.fixture
def database(tmp_path: Path) -> Path:
    path = tmp_path / "nested" / "test.db"
    initialize_database(path)
    return path


def insert_source(connection: sqlite3.Connection, **changes: object) -> None:
    row = SOURCE | changes
    marks = ", ".join(f":{name}" for name in row)
    connection.execute(f"INSERT INTO sources ({', '.join(row)}) VALUES ({marks})", row)  # noqa: S608


def test_initialization_is_repeatable_and_keeps_data(database: Path) -> None:
    with connect(database) as connection:
        insert_source(connection)

    initialize_database(database)

    with connect(database) as connection:
        assert connection.execute("SELECT count(*) FROM sources").fetchone()[0] == 1


def test_a_database_from_another_schema_version_is_not_touched(database: Path) -> None:
    with connect(database) as connection:
        connection.execute("PRAGMA user_version = 99")

    with pytest.raises(RuntimeError, match="schema version 99"):
        initialize_database(database)


def test_foreign_keys_are_enforced_on_every_connection(database: Path) -> None:
    for number in range(2):
        with (
            connect(database) as connection,
            pytest.raises(sqlite3.IntegrityError, match="FOREIGN"),
        ):
            connection.execute(
                "INSERT INTO segments VALUES (?, 'missing', 1, 0, 'Ana', 'Hello')", (str(number),)
            )


def test_a_connection_is_closed_even_after_an_error(database: Path) -> None:
    with pytest.raises(ZeroDivisionError), connect(database) as connection:
        _ = 1 / 0

    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        connection.execute("SELECT 1")


def test_a_failed_transaction_leaves_nothing_behind(database: Path) -> None:
    with connect(database) as connection:
        with pytest.raises(sqlite3.IntegrityError), transaction(connection):
            insert_source(connection)
            connection.execute("INSERT INTO segments VALUES ('s1', 'mtg-test', 1, 0, 'Ana', 'Hi')")
            connection.execute("INSERT INTO segments VALUES ('s2', 'mtg-test', 1, 5, 'Ana', 'Hi')")

        assert connection.execute("SELECT count(*) FROM sources").fetchone()[0] == 0
        assert connection.execute("SELECT count(*) FROM segments").fetchone()[0] == 0


@pytest.mark.parametrize("consent", [0, None, 2, "true"])
def test_the_database_itself_refuses_a_source_without_consent(
    database: Path, consent: object
) -> None:
    with connect(database) as connection, pytest.raises(sqlite3.IntegrityError):
        insert_source(connection, consent=consent)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE sources SET title = 'changed'",
        "DELETE FROM sources",
        "UPDATE segments SET text = 'changed'",
        "DELETE FROM segments",
        "UPDATE ingestion_attempts SET outcome = 'accepted'",
        "DELETE FROM ingestion_attempts",
    ],
)
def test_stored_evidence_and_audit_trail_are_immutable(database: Path, statement: str) -> None:
    with connect(database) as connection:
        insert_source(connection)
        connection.execute("INSERT INTO segments VALUES ('s1', 'mtg-test', 1, 0, 'Ana', 'Hi')")
        connection.execute("INSERT INTO ingestion_attempts VALUES (1, 'now', 'x', 'refused', 'r')")

        with pytest.raises(sqlite3.IntegrityError, match="cannot be"):
            connection.execute(statement)
