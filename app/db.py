"""SQLite schema, connections and transactions.

Every operation opens its own short-lived connection. FastAPI may run parts of one request on
different threads, and a SQLite connection must stay on the thread that opened it.
"""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# The rules that matter most are repeated here, so that no code path can bypass them: a source needs
# consent to exist, a quote must be in its segment, a proposal is pending, and neither stored
# evidence nor original model output can be changed or deleted.
SCHEMA_3 = """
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

# Version 4 adds human review and tracker execution. It keeps every stored row and every protection
# of evidence and model output. Only the review state of a proposal may change, and only in the
# steps that the triggers below allow.
SCHEMA_4 = """
-- The old column accepted nothing but 'pending'. Replacing it leaves all other data alone.
DROP TRIGGER proposals_no_update;
ALTER TABLE proposals DROP COLUMN status;
ALTER TABLE proposals ADD COLUMN status TEXT NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'approved', 'rejected'));
ALTER TABLE proposals ADD COLUMN current_revision INTEGER NOT NULL DEFAULT 1
    CHECK (current_revision > 0);
CREATE INDEX proposals_by_status ON proposals (status, proposal_id);

-- Revision 1 comes from the model. Every later one names the person who made it and why.
ALTER TABLE proposal_revisions ADD COLUMN author TEXT
    CHECK ((revision = 1) = (author IS NULL));
ALTER TABLE proposal_revisions ADD COLUMN reason TEXT
    CHECK ((revision = 1) = (reason IS NULL));
ALTER TABLE proposal_revisions ADD COLUMN corrections_json TEXT NOT NULL DEFAULT '[]';

-- One human decision about one exact revision. An approval stops being valid when a newer revision
-- exists, so it never has to be changed or deleted.
CREATE TABLE reviews (
    review_id      INTEGER PRIMARY KEY,
    proposal_id    INTEGER NOT NULL,
    revision       INTEGER NOT NULL,
    payload_sha256 TEXT NOT NULL,
    decision       TEXT NOT NULL CHECK (decision IN ('approved', 'rejected')),
    reviewer       TEXT NOT NULL CHECK (trim(reviewer) <> ''),
    reason         TEXT CHECK (decision = 'approved' OR reason IS NOT NULL),
    decided_at     TEXT NOT NULL,
    UNIQUE (proposal_id, revision, decision),
    FOREIGN KEY (proposal_id, revision) REFERENCES proposal_revisions (proposal_id, revision)
) STRICT;

-- The durable request to write one approved action to the tracker. The approval fixes the revision
-- and the payload hash. The item ID belongs to an external system, so it is not a foreign key.
CREATE TABLE execution_jobs (
    job_id          INTEGER PRIMARY KEY,
    proposal_id     INTEGER NOT NULL REFERENCES proposals (proposal_id),
    review_id       INTEGER NOT NULL UNIQUE REFERENCES reviews (review_id),
    status          TEXT NOT NULL DEFAULT 'queued'
                    CHECK (status IN ('queued', 'failed', 'succeeded', 'cancelled')),
    tracker_item_id TEXT,
    created_at      TEXT NOT NULL,
    updated_at      TEXT NOT NULL,
    CHECK ((status = 'succeeded') = (tracker_item_id IS NOT NULL))
) STRICT;
CREATE UNIQUE INDEX one_valid_job_per_proposal
    ON execution_jobs (proposal_id) WHERE status <> 'cancelled';
CREATE INDEX open_jobs ON execution_jobs (job_id) WHERE status IN ('queued', 'failed');

-- Every attempt to write to the tracker, whatever came of it. An attempt for a proposal that does
-- not exist is recorded too, so proposal_id is not a foreign key.
CREATE TABLE write_attempts (
    attempt_id      INTEGER PRIMARY KEY,
    attempted_at    TEXT NOT NULL,
    proposal_id     INTEGER NOT NULL,
    job_id          INTEGER REFERENCES execution_jobs (job_id),
    outcome         TEXT NOT NULL
                    CHECK (outcome IN ('created', 'deduplicated', 'blocked', 'failed')),
    reason          TEXT NOT NULL,
    tracker_item_id TEXT
) STRICT;
CREATE INDEX attempts_by_proposal ON write_attempts (proposal_id, attempt_id);

-- The local stand-in for an external tracker. Only MockTracker uses this table. Real trackers
-- contain items without assignee, date or description, so those columns may be empty.
CREATE TABLE mock_tracker_items (
    item_number     INTEGER PRIMARY KEY,
    idempotency_key TEXT UNIQUE,
    title           TEXT NOT NULL,
    description     TEXT,
    assignee        TEXT,
    due_date        TEXT,
    status          TEXT NOT NULL,
    created_at      TEXT
) STRICT;

CREATE TRIGGER proposals_start_pending BEFORE INSERT ON proposals
    WHEN NEW.status <> 'pending' OR NEW.current_revision <> 1
    BEGIN SELECT RAISE(ABORT, 'a new proposal must be pending'); END;
CREATE TRIGGER proposals_facts_no_update BEFORE UPDATE OF
    proposal_id, source_id, run_id, kind, identity_sha256, original_json, created_at ON proposals
    BEGIN SELECT RAISE(ABORT, 'proposals cannot be changed'); END;
CREATE TRIGGER proposals_need_a_review BEFORE UPDATE OF status, current_revision ON proposals
    WHEN NOT (
        -- Either a new revision exists, which always needs a new review ...
        (NEW.status = 'pending' AND OLD.status <> 'rejected'
            AND NEW.current_revision = OLD.current_revision + 1
            AND EXISTS (SELECT 1 FROM proposal_revisions
                WHERE proposal_id = OLD.proposal_id AND revision = NEW.current_revision))
        -- ... or a person has decided about the current one.
        OR (NEW.current_revision = OLD.current_revision AND NEW.status <> OLD.status
            AND OLD.status <> 'rejected'
            AND EXISTS (SELECT 1 FROM reviews
                WHERE proposal_id = OLD.proposal_id AND revision = OLD.current_revision
                  AND decision = NEW.status))
    )
    BEGIN SELECT RAISE(ABORT, 'the status cannot be changed without a review'); END;
CREATE TRIGGER proposals_with_a_job_no_update BEFORE UPDATE OF status, current_revision ON proposals
    WHEN EXISTS (SELECT 1 FROM execution_jobs
        WHERE proposal_id = OLD.proposal_id AND status <> 'cancelled')
    BEGIN SELECT RAISE(ABORT, 'the execution job must be cancelled first'); END;

CREATE TRIGGER revisions_in_order BEFORE INSERT ON proposal_revisions
    WHEN NEW.revision > 1 AND NOT EXISTS (SELECT 1 FROM proposals
        WHERE proposal_id = NEW.proposal_id AND current_revision = NEW.revision - 1
          AND status <> 'rejected')
    BEGIN SELECT RAISE(ABORT, 'a revision must follow the current one'); END;

CREATE TRIGGER reviews_match_the_current_revision BEFORE INSERT ON reviews
    WHEN NOT EXISTS (
        SELECT 1 FROM proposals AS p JOIN proposal_revisions AS r
            ON r.proposal_id = p.proposal_id AND r.revision = p.current_revision
        WHERE p.proposal_id = NEW.proposal_id AND p.current_revision = NEW.revision
          AND r.payload_sha256 = NEW.payload_sha256
          AND (p.status = 'pending' OR (p.status = 'approved' AND NEW.decision = 'rejected'))
    )
    BEGIN SELECT RAISE(ABORT, 'a review must match the current revision'); END;
CREATE TRIGGER reviews_no_update BEFORE UPDATE ON reviews
    BEGIN SELECT RAISE(ABORT, 'reviews cannot be changed'); END;
CREATE TRIGGER reviews_no_delete BEFORE DELETE ON reviews
    BEGIN SELECT RAISE(ABORT, 'reviews cannot be deleted'); END;

CREATE TRIGGER jobs_need_an_approval BEFORE INSERT ON execution_jobs
    WHEN NEW.status <> 'queued' OR NOT EXISTS (
        SELECT 1 FROM proposals AS p JOIN reviews AS v
            ON v.proposal_id = p.proposal_id AND v.revision = p.current_revision
        WHERE p.proposal_id = NEW.proposal_id AND v.review_id = NEW.review_id
          AND p.kind = 'action' AND p.status = 'approved' AND v.decision = 'approved'
    )
    BEGIN SELECT RAISE(ABORT, 'only an approved action can be executed'); END;
CREATE TRIGGER jobs_facts_no_update BEFORE UPDATE OF
    job_id, proposal_id, review_id, created_at ON execution_jobs
    BEGIN SELECT RAISE(ABORT, 'execution jobs cannot be redirected'); END;
CREATE TRIGGER finished_jobs_no_update BEFORE UPDATE ON execution_jobs
    WHEN OLD.status IN ('succeeded', 'cancelled')
    BEGIN SELECT RAISE(ABORT, 'finished execution jobs cannot be changed'); END;
CREATE TRIGGER jobs_no_delete BEFORE DELETE ON execution_jobs
    BEGIN SELECT RAISE(ABORT, 'execution jobs cannot be deleted'); END;
CREATE TRIGGER write_attempts_no_update BEFORE UPDATE ON write_attempts
    BEGIN SELECT RAISE(ABORT, 'the write log cannot be changed'); END;
CREATE TRIGGER write_attempts_no_delete BEFORE DELETE ON write_attempts
    BEGIN SELECT RAISE(ABORT, 'the write log cannot be deleted'); END;
"""

# What can be found by a search. The migration and the services use the same two statements, so
# older and newer records are indexed alike. A turn such as "Let's not do that today" does not name
# its topic, so the turns before and after it are indexed as its context.
_INDEX_SEGMENTS = """
INSERT INTO search_documents (record_type, record_id, source_id, speaker, body, context)
    SELECT 'segment', segment_id, source_id, speaker, text,
        coalesce(lag(text) OVER (PARTITION BY source_id ORDER BY ordinal), '') || ' '
        || coalesce(lead(text) OVER (PARTITION BY source_id ORDER BY ordinal), '')
    FROM segments"""
_INDEX_APPROVED = """
INSERT INTO search_documents (record_type, record_id, source_id, revision, speaker, body)
    SELECT 'proposal', proposal_id, source_id, revision, speaker, body FROM approved_records"""

# Version 5 adds full-text search. search_documents is derived data and can be rebuilt at any time.
# Another kind of record, such as a chat message, needs only its own rows in it.
_SEARCH_TABLES = """
CREATE TABLE search_documents (
    document_id INTEGER PRIMARY KEY,
    record_type TEXT NOT NULL,
    record_id   TEXT NOT NULL,
    source_id   TEXT NOT NULL REFERENCES sources (source_id),
    revision    INTEGER, -- the approved revision; empty for original source content
    speaker     TEXT NOT NULL,
    body        TEXT NOT NULL,
    context     TEXT NOT NULL DEFAULT '', -- neighbouring text; helps to find, is never evidence
    UNIQUE (record_type, record_id)
) STRICT;

-- The index stores no text of its own. The triggers keep it equal to search_documents.
CREATE VIRTUAL TABLE search_index USING fts5(
    body, speaker, context, content='search_documents', content_rowid='document_id',
    tokenize='porter unicode61 remove_diacritics 2'
);
CREATE TRIGGER search_documents_added AFTER INSERT ON search_documents
    BEGIN
        INSERT INTO search_index (rowid, body, speaker, context)
            VALUES (NEW.document_id, NEW.body, NEW.speaker, NEW.context);
    END;
CREATE TRIGGER search_documents_removed AFTER DELETE ON search_documents
    BEGIN
        INSERT INTO search_index (search_index, rowid, body, speaker, context)
            VALUES ('delete', OLD.document_id, OLD.body, OLD.speaker, OLD.context);
    END;
CREATE TRIGGER search_documents_no_update BEFORE UPDATE ON search_documents
    BEGIN SELECT RAISE(ABORT, 'search documents are replaced, not changed'); END;

-- The searchable text of every approved proposal, in its approved revision.
CREATE VIEW approved_records AS
    SELECT p.proposal_id, p.source_id, r.revision,
        coalesce(r.payload_json ->> 'speaker', r.payload_json ->> 'stated_by') AS speaker,
        replace(
            (r.payload_json ->> 'description')
            || ' ' || coalesce(r.payload_json ->> 'owner', '')
            || ' ' || coalesce(r.payload_json ->> 'due_date', '')
            || ' ' || coalesce(r.payload_json ->> 'rationale', '')
            || ' ' || coalesce(r.payload_json ->> 'alternatives', '')
            || ' ' || coalesce(r.payload_json ->> 'affected_area', '')
            || ' ' || coalesce(r.payload_json ->> 'severity_reason', ''),
            'UNSPECIFIED', ''
        ) AS body
    FROM proposals AS p JOIN proposal_revisions AS r
        ON r.proposal_id = p.proposal_id AND r.revision = p.current_revision
    WHERE p.status = 'approved';"""
SCHEMA_5 = f"{_SEARCH_TABLES}{_INDEX_SEGMENTS};{_INDEX_APPROVED};\n"

# Version 6 adds chat. A chat message is stored as a segment, so evidence, approval and search work
# for it as they do for meetings; chat_messages holds what only a message has. Three columns accept
# new values. SQLite cannot change a CHECK, so each of them is replaced by a copy.
SCHEMA_6 = """
ALTER TABLE sources DROP COLUMN source_type;
ALTER TABLE sources ADD COLUMN source_type TEXT NOT NULL DEFAULT 'meeting'
    CHECK (source_type IN ('meeting', 'chat_export'));

DROP TRIGGER proposals_facts_no_update;
DROP TRIGGER jobs_need_an_approval;
-- The default is the one kind that can never become a tracker item by mistake.
ALTER TABLE proposals ADD COLUMN new_kind TEXT NOT NULL DEFAULT 'signal'
    CHECK (new_kind IN ('action', 'decision', 'risk', 'signal'));
UPDATE proposals SET new_kind = kind;
ALTER TABLE proposals DROP COLUMN kind;
ALTER TABLE proposals RENAME COLUMN new_kind TO kind;
CREATE TRIGGER proposals_facts_no_update BEFORE UPDATE OF
    proposal_id, source_id, run_id, kind, identity_sha256, original_json, created_at ON proposals
    BEGIN SELECT RAISE(ABORT, 'proposals cannot be changed'); END;
CREATE TRIGGER jobs_need_an_approval BEFORE INSERT ON execution_jobs
    WHEN NEW.status <> 'queued' OR NOT EXISTS (
        SELECT 1 FROM proposals AS p JOIN reviews AS v
            ON v.proposal_id = p.proposal_id AND v.revision = p.current_revision
        WHERE p.proposal_id = NEW.proposal_id AND v.review_id = NEW.review_id
          AND p.kind = 'action' AND p.status = 'approved' AND v.decision = 'approved'
    )
    BEGIN SELECT RAISE(ABORT, 'only an approved action can be executed'); END;

DROP TRIGGER calls_no_update;
ALTER TABLE model_calls ADD COLUMN new_step TEXT NOT NULL DEFAULT 'extraction'
    CHECK (new_step IN ('extraction', 'reconciliation', 'classification'));
UPDATE model_calls SET new_step = step;
ALTER TABLE model_calls DROP COLUMN step;
ALTER TABLE model_calls RENAME COLUMN new_step TO step;
CREATE TRIGGER calls_no_update BEFORE UPDATE ON model_calls
    BEGIN SELECT RAISE(ABORT, 'model output cannot be changed'); END;

-- Direct messages and channels without consent cannot be stored at all.
CREATE TABLE chat_channels (
    source_id    TEXT NOT NULL REFERENCES sources (source_id),
    channel_id   TEXT NOT NULL,
    name         TEXT NOT NULL,
    channel_type TEXT NOT NULL CHECK (channel_type = 'project'),
    consent      INTEGER NOT NULL CHECK (consent = 1),
    PRIMARY KEY (source_id, channel_id)
) STRICT, WITHOUT ROWID;

-- Only messages that were classified as a signal. Noise and unclassified messages are not stored.
-- A message has one row, even if several exports contain it. The first message of its thread may
-- have been noise, so thread_id is not a foreign key.
CREATE TABLE chat_messages (
    segment_id TEXT PRIMARY KEY REFERENCES segments (segment_id),
    source_id  TEXT NOT NULL,
    channel_id TEXT NOT NULL,
    message_id TEXT NOT NULL,
    thread_id  TEXT,
    sent_at    TEXT NOT NULL,
    UNIQUE (channel_id, message_id),
    FOREIGN KEY (source_id, channel_id) REFERENCES chat_channels (source_id, channel_id)
) STRICT;

CREATE TRIGGER chat_channels_no_update BEFORE UPDATE ON chat_channels
    BEGIN SELECT RAISE(ABORT, 'stored channels cannot be changed'); END;
CREATE TRIGGER chat_channels_no_delete BEFORE DELETE ON chat_channels
    BEGIN SELECT RAISE(ABORT, 'stored channels cannot be deleted'); END;
CREATE TRIGGER chat_messages_no_update BEFORE UPDATE ON chat_messages
    BEGIN SELECT RAISE(ABORT, 'stored messages cannot be changed'); END;
CREATE TRIGGER chat_messages_no_delete BEFORE DELETE ON chat_messages
    BEGIN SELECT RAISE(ABORT, 'stored messages cannot be deleted'); END;

DROP VIEW approved_records;
CREATE VIEW approved_records AS
    SELECT p.proposal_id, p.source_id, r.revision,
        coalesce(
            r.payload_json ->> 'speaker',
            r.payload_json ->> 'stated_by',
            r.payload_json ->> 'author'
        ) AS speaker,
        replace(
            (r.payload_json ->> 'description')
            || ' ' || coalesce(r.payload_json ->> 'owner', '')
            || ' ' || coalesce(r.payload_json ->> 'due_date', '')
            || ' ' || coalesce(r.payload_json ->> 'rationale', '')
            || ' ' || coalesce(r.payload_json ->> 'alternatives', '')
            || ' ' || coalesce(r.payload_json ->> 'affected_area', '')
            || ' ' || coalesce(r.payload_json ->> 'severity_reason', ''),
            'UNSPECIFIED', ''
        ) AS body
    FROM proposals AS p JOIN proposal_revisions AS r
        ON r.proposal_id = p.proposal_id AND r.revision = p.current_revision
    WHERE p.status = 'approved';
"""

_DIGEST_TABLES = """
-- One digest per channel, local day and slot. A slot is a local time with its UTC offset, such as
-- 18:00:00+05:30, so that together with the day it names one instant, whatever the time zone is
-- called and also on a day when the clocks change.
CREATE TABLE digests (
    digest_id     INTEGER PRIMARY KEY,
    channel_id    TEXT NOT NULL,
    channel_name  TEXT NOT NULL,
    local_date    TEXT NOT NULL,
    slot          TEXT NOT NULL,
    timezone      TEXT NOT NULL,
    starts_at     TEXT NOT NULL,
    cutoff        TEXT NOT NULL,
    started_by    TEXT NOT NULL CHECK (started_by IN ('schedule', 'manual')),
    created_at    TEXT NOT NULL,
    left_out_json TEXT NOT NULL,
    UNIQUE (channel_id, local_date, slot)
) STRICT;

-- item_json is the line as it was shown, with its evidence.
CREATE TABLE digest_items (
    digest_id   INTEGER NOT NULL REFERENCES digests (digest_id),
    section     TEXT NOT NULL CHECK (section IN ('moved', 'needs_attention', 'to_decide')),
    position    INTEGER NOT NULL CHECK (position BETWEEN 1 AND
        CASE section WHEN 'moved' THEN 3 WHEN 'needs_attention' THEN 2 ELSE 1 END),
    proposal_id INTEGER NOT NULL,
    revision    INTEGER NOT NULL,
    item_json   TEXT NOT NULL
        CHECK (coalesce(json_array_length(item_json, '$.evidence'), 0) > 0),
    PRIMARY KEY (digest_id, section, position),
    UNIQUE (digest_id, proposal_id),
    FOREIGN KEY (proposal_id, revision) REFERENCES proposal_revisions (proposal_id, revision)
) STRICT;

-- One row per attempt, whatever came of it. The reason never contains source content.
CREATE TABLE digest_runs (
    run_id     INTEGER PRIMARY KEY,
    ran_at     TEXT NOT NULL,
    started_by TEXT NOT NULL CHECK (started_by IN ('schedule', 'manual')),
    channel_id TEXT NOT NULL,
    local_date TEXT NOT NULL,
    slot       TEXT NOT NULL,
    outcome    TEXT NOT NULL CHECK (outcome IN ('created', 'duplicate', 'failed')),
    reason     TEXT NOT NULL,
    digest_id  INTEGER REFERENCES digests (digest_id),
    CHECK ((outcome = 'failed') = (digest_id IS NULL))
) STRICT;
"""

_DIGEST_TRIGGERS = """
CREATE TRIGGER digest_items_need_an_approval BEFORE INSERT ON digest_items
    WHEN NOT EXISTS (
        SELECT 1 FROM proposals AS p
        JOIN sources AS s ON s.source_id = p.source_id AND s.consent = 1
        JOIN reviews AS v ON v.proposal_id = p.proposal_id AND v.revision = p.current_revision
        JOIN digests AS d ON d.digest_id = NEW.digest_id
        WHERE p.proposal_id = NEW.proposal_id AND p.current_revision = NEW.revision
          AND p.status = 'approved' AND v.decision = 'approved'
          AND unixepoch(v.decided_at, 'subsec') <= unixepoch(d.cutoff, 'subsec')
    )
    BEGIN SELECT RAISE(ABORT, 'a digest can only show what was approved by its cutoff'); END;
CREATE TRIGGER digests_no_update BEFORE UPDATE ON digests
    BEGIN SELECT RAISE(ABORT, 'digests cannot be changed'); END;
CREATE TRIGGER digests_no_delete BEFORE DELETE ON digests
    BEGIN SELECT RAISE(ABORT, 'digests cannot be deleted'); END;
CREATE TRIGGER digest_items_no_update BEFORE UPDATE ON digest_items
    BEGIN SELECT RAISE(ABORT, 'digests cannot be changed'); END;
CREATE TRIGGER digest_items_no_delete BEFORE DELETE ON digest_items
    BEGIN SELECT RAISE(ABORT, 'digests cannot be deleted'); END;
CREATE TRIGGER digest_runs_no_update BEFORE UPDATE ON digest_runs
    BEGIN SELECT RAISE(ABORT, 'the digest log cannot be changed'); END;
CREATE TRIGGER digest_runs_no_delete BEFORE DELETE ON digest_runs
    BEGIN SELECT RAISE(ABORT, 'the digest log cannot be deleted'); END;
"""

SCHEMA_7 = _DIGEST_TABLES + _DIGEST_TRIGGERS

# Version 8: a digest made by hand has a key of its own, so it can never take the place of the
# scheduled one. SQLite cannot change a UNIQUE rule, so the tables are made again and copied. The
# triggers follow last, because stored digests may show records that were edited since.
SCHEMA_8 = f"""
ALTER TABLE digest_items RENAME TO old_digest_items;
ALTER TABLE digest_runs RENAME TO old_digest_runs;
ALTER TABLE digests RENAME TO old_digests;
{
    _DIGEST_TABLES.replace(
        "UNIQUE (channel_id, local_date, slot)", "UNIQUE (channel_id, local_date, slot, started_by)"
    )
}
INSERT INTO digests SELECT * FROM old_digests;
INSERT INTO digest_items SELECT * FROM old_digest_items;
INSERT INTO digest_runs SELECT * FROM old_digest_runs;
DROP TABLE old_digest_items;
DROP TABLE old_digest_runs;
DROP TABLE old_digests;
{_DIGEST_TRIGGERS}
-- A tracker write that has started and not yet ended. A row that stays behind belongs to a process
-- that was killed, and is moved to the write log later.
CREATE TABLE open_write_attempts (
    open_id     INTEGER PRIMARY KEY,
    proposal_id INTEGER NOT NULL,
    started_at  TEXT NOT NULL
) STRICT;
"""  # noqa: S608 (fixed text only)

# Each entry brings a database to the given version. New databases run all of them, so a migrated
# database and a new one always have the same schema.
MIGRATIONS = (
    (3, SCHEMA_3),
    (4, SCHEMA_4),
    (5, SCHEMA_5),
    (6, SCHEMA_6),
    (7, SCHEMA_7),
    (8, SCHEMA_8),
)
SCHEMA_VERSION = MIGRATIONS[-1][0]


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
        if connection.in_transaction:  # SQLite itself rolls back after some errors
            connection.execute("ROLLBACK")
        raise


def initialize_database(database_path: Path) -> None:
    """Create the database, or bring an older one up to date. Existing data is kept.

    All steps run in one transaction: after an error, the file is exactly as it was before.

    Raises:
        RuntimeError: the file has a schema version that cannot be migrated.
    """
    database_path.parent.mkdir(parents=True, exist_ok=True)
    with connect(database_path) as connection, transaction(connection):
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version != 0 and version not in dict(MIGRATIONS):
            raise RuntimeError(
                f"The database has schema version {version}, but this application needs "
                f"{SCHEMA_VERSION} and cannot convert it. Move the file away and seed again."
            )
        for target, script in MIGRATIONS:
            if target > version:
                _run_script(connection, script)
                connection.execute(f"PRAGMA user_version = {target}")


def _run_script(connection: sqlite3.Connection, script: str) -> None:
    """Run statements one by one, because executescript() would commit the open transaction."""
    statement = ""
    for line in script.splitlines(keepends=True):
        statement += line
        if sqlite3.complete_statement(statement):
            connection.execute(statement)
            statement = ""


def index_source(connection: sqlite3.Connection, source_id: str) -> None:
    """Make a newly stored source searchable, within the transaction that stores it."""
    connection.execute(f"{_INDEX_SEGMENTS} WHERE source_id = ?", (source_id,))


def index_messages(connection: sqlite3.Connection, source_id: str) -> None:
    """Make newly stored chat messages searchable, within the transaction that stores them.

    Neighbouring messages often belong to other conversations, so the context of a reply is only the
    message that started its thread, if that one is stored. Takes one indexed lookup per message.
    """
    connection.execute(
        "INSERT INTO search_documents (record_type, record_id, source_id, speaker, body, context)"
        " SELECT 'segment', s.segment_id, s.source_id, s.speaker, s.text, coalesce(start.text, '')"
        " FROM chat_messages AS m JOIN segments AS s ON s.segment_id = m.segment_id"
        " LEFT JOIN chat_messages AS first"
        "  ON first.channel_id = m.channel_id AND first.message_id = m.thread_id"
        " LEFT JOIN segments AS start ON start.segment_id = first.segment_id"
        " WHERE m.source_id = ? AND NOT EXISTS (SELECT 1 FROM search_documents AS d"
        "  WHERE d.record_type = 'segment' AND d.record_id = m.segment_id)",
        (source_id,),
    )


def index_proposal(connection: sqlite3.Connection, proposal_id: int) -> None:
    """Make the index agree with a proposal after its status or revision changed.

    Its earlier entry is always removed. Only an approved proposal gets a new one.
    """
    connection.execute(
        "DELETE FROM search_documents WHERE record_type = 'proposal' AND record_id = ?",
        (str(proposal_id),),
    )
    connection.execute(f"{_INDEX_APPROVED} WHERE proposal_id = ?", (proposal_id,))
