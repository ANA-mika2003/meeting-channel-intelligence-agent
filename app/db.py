"""SQLite schema, connections and transactions.

Every operation opens its own short-lived connection. FastAPI may run parts of one request on
different threads, and a SQLite connection must stay on the thread that opened it.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 1

# The rules that matter most are repeated here, so that no code path can bypass them: a source needs
# consent to exist, and stored evidence can be neither changed nor deleted.
SCHEMA = """
CREATE TABLE sources (
    source_id         TEXT PRIMARY KEY,
    source_type       TEXT NOT NULL CHECK (source_type = 'meeting'),
    title             TEXT NOT NULL,
    started_at        TEXT NOT NULL,
    timezone          TEXT NOT NULL,
    duration_seconds  INTEGER NOT NULL CHECK (duration_seconds > 0),
    channel_id        TEXT,
    participants_json TEXT NOT NULL,
    consent           INTEGER NOT NULL CHECK (consent = 1),
    content_sha256    TEXT NOT NULL UNIQUE,
    fingerprint       TEXT NOT NULL UNIQUE,
    segment_count     INTEGER NOT NULL CHECK (segment_count > 0),
    status            TEXT NOT NULL DEFAULT 'normalized' CHECK (status = 'normalized'),
    ingested_at       TEXT NOT NULL
) STRICT;

CREATE TABLE segments (
    segment_id    TEXT PRIMARY KEY,
    source_id     TEXT NOT NULL REFERENCES sources (source_id),
    ordinal       INTEGER NOT NULL CHECK (ordinal > 0),
    start_seconds INTEGER NOT NULL CHECK (start_seconds >= 0),
    speaker       TEXT NOT NULL,
    text          TEXT NOT NULL,
    UNIQUE (source_id, ordinal),
    UNIQUE (source_id, start_seconds)
) STRICT;

-- One row per attempt, whatever the outcome. source_id is not a foreign key, because refused and
-- rejected sources are never stored. The reason never contains source content.
CREATE TABLE ingestion_attempts (
    attempt_id   INTEGER PRIMARY KEY,
    attempted_at TEXT NOT NULL,
    source_id    TEXT,
    outcome      TEXT NOT NULL,
    reason       TEXT NOT NULL
) STRICT;

CREATE TRIGGER sources_no_update BEFORE UPDATE ON sources
    BEGIN SELECT RAISE(ABORT, 'stored sources cannot be changed'); END;
CREATE TRIGGER sources_no_delete BEFORE DELETE ON sources
    BEGIN SELECT RAISE(ABORT, 'stored sources cannot be deleted'); END;
CREATE TRIGGER segments_no_update BEFORE UPDATE ON segments
    BEGIN SELECT RAISE(ABORT, 'stored segments cannot be changed'); END;
CREATE TRIGGER segments_no_delete BEFORE DELETE ON segments
    BEGIN SELECT RAISE(ABORT, 'stored segments cannot be deleted'); END;
CREATE TRIGGER attempts_no_update BEFORE UPDATE ON ingestion_attempts
    BEGIN SELECT RAISE(ABORT, 'the audit trail cannot be changed'); END;
CREATE TRIGGER attempts_no_delete BEFORE DELETE ON ingestion_attempts
    BEGIN SELECT RAISE(ABORT, 'the audit trail cannot be deleted'); END;
"""


@contextmanager
def connect(database_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a configured connection and always close it."""
    # isolation_level=None turns off implicit transactions; `transaction` starts them explicitly.
    connection = sqlite3.connect(database_path, timeout=5, isolation_level=None)
    try:
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")  # off by default on every new connection
        yield connection
    finally:
        connection.close()


@contextmanager
def transaction(connection: sqlite3.Connection) -> Iterator[None]:
    """Run a block atomically: commit on success, roll back on any error.

    IMMEDIATE takes the write lock at once, so a check followed by an insert cannot race with
    another writer.
    """
    connection.execute("BEGIN IMMEDIATE")
    try:
        yield
        connection.execute("COMMIT")
    except BaseException:
        connection.execute("ROLLBACK")
        raise


def initialize_database(database_path: Path) -> None:
    """Create the database if needed. Safe to call repeatedly; existing data is kept.

    Raises:
        RuntimeError: the file was created by a different schema version.
    """
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(database_path) as connection, transaction(connection):
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == SCHEMA_VERSION:
            return
        if version != 0:
            raise RuntimeError(
                f"The database has schema version {version}, but this application needs "
                f"{SCHEMA_VERSION}. Move the file away and seed again."
            )
        # executescript() would commit the open transaction, so run the statements one by one.
        statement = ""
        for line in SCHEMA.splitlines(keepends=True):
            statement += line
            if sqlite3.complete_statement(statement):
                connection.execute(statement)
                statement = ""
        connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
