import json
import sqlite3
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import db
from app.approval import approve, edit_proposal
from app.db import connect, initialize_database, transaction
from app.digest_runs import generate_digest
from app.ingestion import ingest_meeting
from app.proposals import get_proposal, process_source
from app.retrieval import search
from app.schemas import ApprovalRequest, EditRequest
from tests import test_proposals as garden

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


def fill_with_proposals(path: Path) -> None:
    """Store a meeting with one proposal of each kind, using the real pipeline."""
    initialize_database(path)
    metadata = garden.as_source(json.dumps(garden.METADATA))
    ingest_meeting(path, metadata, garden.as_source(garden.TRANSCRIPT))
    script = garden.answer(actions=[garden.FENCE], decisions=[garden.PATHS], risks=[garden.PUMP])
    process_source(path, garden.GARDEN, garden.ScriptedClient(script), garden.SETTINGS)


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


# --- Migration ----------------------------------------------------------------------------------


@pytest.fixture
def phase_4_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """A version 3 database with real extraction results: a run, model calls and proposals."""
    current, old = tmp_path / "current.db", tmp_path / "old.db"
    fill_with_proposals(current)
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:1])
        initialize_database(old)
    copy_tables(current, old, ("sources", "segments", "ingestion_attempts", *RESULT_TABLES))
    return old


def copy_tables(current: Path, old: Path, tables: tuple[str, ...]) -> None:
    """Copy rows into an older database, which decides which columns there are."""
    with connect(old) as connection:
        connection.execute("ATTACH ? AS current", (str(current),))
        for table in tables:
            names = ", ".join(columns(connection, table))
            connection.execute(
                f"INSERT INTO main.{table} ({names}) SELECT {names} FROM current.{table}"  # noqa: S608
            )


RESULT_TABLES = (
    "extraction_runs",
    "model_calls",
    "proposals",
    "proposal_revisions",
    "proposal_evidence",
)


def columns(connection: sqlite3.Connection, table: str) -> list[str]:
    return [row["name"] for row in connection.execute(f"PRAGMA main.table_info({table})")]


def contents(path: Path, names: dict[str, list[str]] | None = None) -> dict[str, list[tuple]]:
    """All rows of all tables, restricted to the given columns."""
    with connect(path) as connection:
        tables = names or {
            row["name"]: columns(connection, row["name"])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        return {
            table: [
                tuple(row)
                for row in connection.execute(
                    f"SELECT {', '.join(fields)} FROM {table} ORDER BY 1, 2"  # noqa: S608
                )
            ]
            for table, fields in tables.items()
        }


def schema(path: Path) -> list[tuple]:
    with connect(path) as connection:
        query = "SELECT type, name, sql FROM sqlite_master ORDER BY 1, 2"
        return [tuple(row) for row in connection.execute(query)]


def test_migration_keeps_every_stored_value_and_gives_the_same_schema(
    phase_4_database: Path, database: Path
) -> None:
    with connect(phase_4_database) as connection:
        names = {
            row["name"]: columns(connection, row["name"])
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
    before = contents(phase_4_database, names)
    assert len(before["proposals"]) == 3
    assert before["proposal_evidence"]

    initialize_database(phase_4_database)

    assert contents(phase_4_database, names) == before
    assert schema(phase_4_database) == schema(database)
    with connect(phase_4_database) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE proposals SET original_json = '[]'")


def test_migrated_proposals_can_be_reviewed(phase_4_database: Path) -> None:
    initialize_database(phase_4_database)

    proposal = get_proposal(phase_4_database, 1)
    request = ApprovalRequest(
        expected_revision=1, payload_sha256=proposal.payload_sha256, reviewer="Rae"
    )

    assert (proposal.status, proposal.reviews) == ("pending", [])
    assert approve(phase_4_database, 1, request).status == "approved"


def test_a_failed_migration_changes_nothing(
    phase_4_database: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    before = (schema(phase_4_database), contents(phase_4_database))
    broken = (*db.MIGRATIONS[:1], (4, db.SCHEMA_4 + "\nINSERT INTO missing VALUES (1);\n"))
    monkeypatch.setattr(db, "MIGRATIONS", broken)

    with pytest.raises(sqlite3.OperationalError, match="missing"):
        initialize_database(phase_4_database)

    assert (schema(phase_4_database), contents(phase_4_database)) == before
    with connect(phase_4_database) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 3


def test_migration_makes_existing_records_searchable(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The backfill must give the same index as the services do."""
    path = tmp_path / "phase_5.db"
    fill_with_proposals(path)
    for proposal_id in (1, 2):
        proposal = get_proposal(path, proposal_id)
        request = ApprovalRequest(
            expected_revision=1, payload_sha256=proposal.payload_sha256, reviewer="Rae"
        )
        approve(path, proposal_id, request)
    query = (
        "SELECT record_type, record_id, source_id, revision, speaker, body, context"
        " FROM search_documents ORDER BY 1, 2"
    )
    by_services = garden.rows(path, query)
    assert [row[0] for row in by_services].count("proposal") == 2

    # The same records in a version 4 database, where nothing is indexed.
    old = tmp_path / "old.db"
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:2])
        initialize_database(old)
    copy_tables(path, old, ("sources", "segments", *RESULT_TABLES[:2]))
    with connect(old) as connection:
        # Rebuild the review step by step, as the triggers demand.
        connection.execute("ATTACH ? AS current", (str(path),))
        names = ", ".join(columns(connection, "proposals"))
        source = names.replace("status", "'pending'")
        connection.execute(
            f"INSERT INTO main.proposals ({names}) SELECT {source} FROM current.proposals"  # noqa: S608
        )
    copy_tables(path, old, (*RESULT_TABLES[3:], "reviews"))
    with connect(old) as connection:
        connection.execute("UPDATE proposals SET status = 'approved' WHERE proposal_id IN (1, 2)")
    initialize_database(old)

    assert garden.rows(old, query) == by_services
    assert search(old, "fence").passages[0].text


def test_records_approved_before_the_digest_existed_can_be_in_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "phase_7.db"
    metadata = garden.METADATA | {"channel_id": "beds"}
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:4])
        patch.setattr(garden, "METADATA", metadata)
        patch.setattr("app.approval.utc_now", lambda: "2026-03-04T18:20:00+00:00")
        fill_with_proposals(path)
        proposal = get_proposal(path, 1)
        request = ApprovalRequest(
            expected_revision=1, payload_sha256=proposal.payload_sha256, reviewer="Rae"
        )
        approve(path, 1, request)
    before = contents(path)
    assert "digests" not in before

    initialize_database(path)

    assert {table: values for table, values in contents(path).items() if table in before} == before
    settings = garden.SETTINGS.model_copy(update={"app_timezone": ZoneInfo("Europe/London")})
    run_at = datetime.fromisoformat("2026-03-04T18:30:00+00:00")
    digest, _ = generate_digest(path, settings, "beds", run_at)
    assert [item.proposal_id for item in digest.content.moved] == [1]


def test_stored_digests_survive_the_migration_even_if_a_record_changed_since(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "phase_8.db"
    with monkeypatch.context() as patch:
        patch.setattr(db, "MIGRATIONS", db.MIGRATIONS[:5])
        patch.setattr(garden, "METADATA", garden.METADATA | {"channel_id": "beds"})
        patch.setattr("app.approval.utc_now", lambda: "2026-03-04T18:20:00+00:00")
        # The older code had no journal of attempts, so approve without executing.
        fill_with_proposals(path)
        for proposal_id in (1, 2):
            seen = get_proposal(path, proposal_id)
            request = ApprovalRequest(
                expected_revision=1, payload_sha256=seen.payload_sha256, reviewer="Rae"
            )
            approve(path, proposal_id, request)
    settings = garden.SETTINGS.model_copy(update={"app_timezone": ZoneInfo("Europe/London")})
    run_at = datetime.fromisoformat("2026-03-04T18:30:00+00:00")
    digest, _ = generate_digest(path, settings, "beds", run_at)
    assert digest.content.moved
    edited = EditRequest(expected_revision=1, reviewer="Rae", reason="x", changes={"owner": "Bo"})
    edit_proposal(path, 1, edited)
    before = contents(path)

    initialize_database(path)

    after = contents(path)
    assert {name: rows for name, rows in after.items() if name in before} == before
    assert not [name for name in after if name.startswith("old_")]
    with connect(path) as connection:
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        with pytest.raises(sqlite3.IntegrityError, match="cannot be changed"):
            connection.execute("UPDATE digests SET slot = 'x'")
