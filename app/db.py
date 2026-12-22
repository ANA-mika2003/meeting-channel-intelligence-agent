"""SQLite schema, connections and transactions.

Every operation opens its own short-lived connection. FastAPI may run parts of one request on
different threads, and a SQLite connection must stay on the thread that opened it.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

SCHEMA_VERSION = 3

# The rules that matter most are repeated here, so that no code path can bypass them: a source needs
# consent to exist, a quote must be in its segment, a proposal is pending, and neither stored
# evidence nor original model output can be changed or deleted.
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
    UNIQUE (source_id, ordinal)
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

-- One extraction of one source. A run is claimed as 'running' and finished exactly once.
CREATE TABLE extraction_runs (
    run_id           INTEGER PRIMARY KEY,
    source_id        TEXT NOT NULL REFERENCES sources (source_id),
    status           TEXT NOT NULL DEFAULT 'running'
                     CHECK (status IN ('running', 'succeeded', 'empty', 'partial', 'failed')),
    started_at       TEXT NOT NULL,
    expires_at       REAL NOT NULL, -- Unix time after which a crashed run may be replaced
    finished_at      TEXT,
    duration_ms      INTEGER,
    model            TEXT NOT NULL,
    prompt_version   TEXT NOT NULL,
    prompt_sha256    TEXT NOT NULL,
    chunks_json      TEXT NOT NULL DEFAULT '[]',
    problems_json    TEXT NOT NULL DEFAULT '[]',
    set_aside_json   TEXT NOT NULL DEFAULT '[]',
    CHECK ((status = 'running') = (finished_at IS NULL))
) STRICT;
CREATE INDEX runs_by_source ON extraction_runs (source_id, run_id);
CREATE UNIQUE INDEX one_running_extraction_per_source
    ON extraction_runs (source_id) WHERE status = 'running';

-- Every answer of the model exactly as received, including the ones that were rejected.
CREATE TABLE model_calls (
    call_id       INTEGER PRIMARY KEY,
    run_id        INTEGER NOT NULL REFERENCES extraction_runs (run_id),
    step          TEXT NOT NULL CHECK (step IN ('extraction', 'reconciliation')),
    first_segment INTEGER,
    last_segment  INTEGER,
    attempt       INTEGER NOT NULL,
    latency_ms    INTEGER NOT NULL,
    raw_output    TEXT,
    problems_json TEXT NOT NULL
) STRICT;
CREATE INDEX calls_by_run ON model_calls (run_id);

CREATE TABLE proposals (
    proposal_id     INTEGER PRIMARY KEY,
    source_id       TEXT NOT NULL REFERENCES sources (source_id),
    run_id          INTEGER NOT NULL REFERENCES extraction_runs (run_id),
    kind            TEXT NOT NULL CHECK (kind IN ('action', 'decision', 'risk')),
    status          TEXT NOT NULL DEFAULT 'pending' CHECK (status = 'pending'),
    identity_sha256 TEXT NOT NULL, -- same finding, same hash: a repeat cannot be stored
    original_json   TEXT NOT NULL,
    created_at      TEXT NOT NULL,
    UNIQUE (source_id, identity_sha256)
) STRICT;
CREATE INDEX proposals_by_source ON proposals (source_id, proposal_id);

-- Revision 1 is what the model proposed. Human edits will add revisions, never replace one.
CREATE TABLE proposal_revisions (
    proposal_id    INTEGER NOT NULL REFERENCES proposals (proposal_id),
    revision       INTEGER NOT NULL CHECK (revision > 0),
    payload_json   TEXT NOT NULL,
    payload_sha256 TEXT NOT NULL,
    created_at     TEXT NOT NULL,
    PRIMARY KEY (proposal_id, revision)
) STRICT, WITHOUT ROWID;

-- Speaker and time are not repeated here: they always come from the segment itself.
CREATE TABLE proposal_evidence (
    proposal_id INTEGER NOT NULL REFERENCES proposals (proposal_id),
    position    INTEGER NOT NULL,
    field       TEXT NOT NULL,
    segment_id  TEXT NOT NULL REFERENCES segments (segment_id),
    quote       TEXT NOT NULL CHECK (trim(quote) <> ''),
    PRIMARY KEY (proposal_id, position)
) STRICT, WITHOUT ROWID;

CREATE TRIGGER evidence_must_be_literal BEFORE INSERT ON proposal_evidence
    WHEN NOT EXISTS (
        SELECT 1 FROM segments JOIN proposals USING (source_id)
        WHERE segment_id = NEW.segment_id AND proposal_id = NEW.proposal_id
          AND instr(text, NEW.quote) > 0
    )
    BEGIN SELECT RAISE(ABORT, 'the quote is not in the cited segment of this source'); END;

CREATE TRIGGER finished_runs_no_update BEFORE UPDATE ON extraction_runs WHEN OLD.status <> 'running'
    BEGIN SELECT RAISE(ABORT, 'finished runs cannot be changed'); END;
CREATE TRIGGER runs_no_delete BEFORE DELETE ON extraction_runs
    BEGIN SELECT RAISE(ABORT, 'runs cannot be deleted'); END;
CREATE TRIGGER calls_no_update BEFORE UPDATE ON model_calls
    BEGIN SELECT RAISE(ABORT, 'model output cannot be changed'); END;
CREATE TRIGGER calls_no_delete BEFORE DELETE ON model_calls
    BEGIN SELECT RAISE(ABORT, 'model output cannot be deleted'); END;
CREATE TRIGGER proposals_no_update BEFORE UPDATE ON proposals
    BEGIN SELECT RAISE(ABORT, 'proposals cannot be changed'); END;
CREATE TRIGGER proposals_no_delete BEFORE DELETE ON proposals
    BEGIN SELECT RAISE(ABORT, 'proposals cannot be deleted'); END;
CREATE TRIGGER revisions_no_update BEFORE UPDATE ON proposal_revisions
    BEGIN SELECT RAISE(ABORT, 'revisions cannot be changed'); END;
CREATE TRIGGER revisions_no_delete BEFORE DELETE ON proposal_revisions
    BEGIN SELECT RAISE(ABORT, 'revisions cannot be deleted'); END;
CREATE TRIGGER evidence_no_update BEFORE UPDATE ON proposal_evidence
    BEGIN SELECT RAISE(ABORT, 'evidence cannot be changed'); END;
CREATE TRIGGER evidence_no_delete BEFORE DELETE ON proposal_evidence
    BEGIN SELECT RAISE(ABORT, 'evidence cannot be deleted'); END;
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
