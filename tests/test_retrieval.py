"""Search: only eligible records, safe queries, sensible ranking, and no writes."""

import json
import sqlite3
from pathlib import Path

import pytest

from app import retrieval
from app.approval import IntegrityError, edit_proposal, reject
from app.db import connect
from app.ingestion import ingest_meeting
from app.retrieval import EvidenceChangedError, require_unchanged, search, search_terms
from app.schemas import Passage
from tests.test_approval import (
    COMPOST_ID,
    DECISION_ID,
    FENCE_ID,
    approve_current,
    edit,
    get_proposal,
    rejection_of,
    reviewable,  # noqa: F401 (fixture)
    tamper,
)
from tests.test_grounding import LINES
from tests.test_proposals import GARDEN, METADATA, as_source, database, rows  # noqa: F401

REFUSED = "refused_without_consent"


def store(path: Path, source_id: str, *texts: str, **changes: object) -> None:
    """Store a short meeting in which Ana Lima says everything."""
    metadata = json.dumps(METADATA | {"source_id": source_id, "title": source_id} | changes)
    lines = "\n".join(f"[00:00:{n:02}] Ana Lima: {text}" for n, text in enumerate(texts))
    result = ingest_meeting(path, as_source(metadata), as_source(lines))
    assert result.outcome == ("accepted" if changes.get("consent", True) else REFUSED)


def found(path: Path, question: str, record_type: str = "segment") -> list[Passage]:
    return [p for p in search(path, question).passages if p.record_type == record_type]


def indexed(path: Path) -> list[tuple]:
    query = "SELECT record_type, record_id, revision FROM search_documents ORDER BY document_id"
    return [row for row in rows(path, query) if row[0] == "proposal"]


# --- What is found -------------------------------------------------------------------------------


def test_a_passage_carries_its_stored_origin(database: Path) -> None:  # noqa: F811
    passage = search(database, "Who repairs the greenhouse roof?").passages[0]

    assert (passage.rank, passage.record_type, passage.source_id) == (1, "segment", GARDEN)
    assert (passage.segment_id, passage.timestamp) == (f"{GARDEN}:00001", "00:00:01")
    assert (passage.speaker, passage.text) == LINES[0]
    assert passage.spoken_at == "2026-03-04T18:00:01+00:00"
    assert passage.approved_record is None


def test_other_word_forms_accents_and_case_are_found(database: Path) -> None:  # noqa: F811
    store(database, "cafe-talk", "The café terrace needs new chairs.")

    assert found(database, "PAINTING fences?")[0].text == LINES[2][1]
    assert found(database, "cafe chair")[0].source_id == "cafe-talk"


def test_a_turn_is_found_through_its_neighbours_but_ranks_lower(
    database: Path,  # noqa: F811
) -> None:
    store(database, "parking-talk", "What about bicycle racks?", "Not this year.", "Fine.")

    passages = found(database, "bicycle racks")

    assert [p.text for p in passages] == ["What about bicycle racks?", "Not this year."]


def test_one_long_meeting_does_not_hide_other_sources(database: Path) -> None:  # noqa: F811
    store(database, "tulip-one", *["Tulip bulbs."] * 40)
    for name in ("tulip-two", "tulip-three", "tulip-four"):
        store(database, name, f"In the {name} meeting somebody also mentioned a tulip, briefly.")

    result = search(database, "tulip bulbs")

    assert len(result.passages) == retrieval.MAX_PASSAGES + 2
    assert [s.rank for s in result.sources] == [1, 2, 3]
    assert result.sources[0].source_id == "tulip-one"
    assert len({s.source_id for s in result.sources}) == 3
    assert {p.source_id for p in result.passages} == {s.source_id for s in result.sources}
    assert [p.rank for p in result.passages] == list(range(1, len(result.passages) + 1))
    assert [p.score for p in result.passages] == sorted(p.score for p in result.passages)


def test_a_very_long_turn_is_cut_to_a_literal_part_around_the_match(
    database: Path,  # noqa: F811
) -> None:
    text = "filler " * 1000 + "the orchid is blue " + "filler " * 1000
    store(database, "long-talk", text)

    [passage] = found(database, "orchid")

    assert len(passage.text) <= retrieval.MAX_PASSAGE_CHARACTERS
    assert "the orchid is blue" in passage.text
    assert passage.text in text


# --- Unusual questions ----------------------------------------------------------------------------


def test_only_topic_words_are_searched() -> None:
    assert search_terms("What did the client's team say about the 5 QR-codes?") == [
        "client",
        "team",
        "say",
        "5",
        "qr",
        "codes",
    ]
    assert len(search_terms(" ".join(f"word{n}" for n in range(100)))) == retrieval.MAX_TERMS


@pytest.mark.parametrize("question", ["", "???", "Why did we do that?", "zeppelin", "\x00", "''"])
def test_questions_without_a_match_find_nothing(database: Path, question: str) -> None:  # noqa: F811
    result = search(database, question)

    assert (result.sources, result.passages) == ([], [])


@pytest.mark.parametrize(
    "question",
    [
        '"fence" OR (',
        "fence AND NOT fence",
        "fence*",
        "body:fence",
        "NEAR(fence paint, 1)",
        "fence'; DROP TABLE sources; --",
        "{fence} ^fence -fence + fence",
    ],
)
def test_search_syntax_in_a_question_is_plain_text(database: Path, question: str) -> None:  # noqa: F811
    assert LINES[2][1] in {p.text for p in found(database, question)}
    assert rows(database, "SELECT count(*) FROM sources") == [(1,)]


# --- Approved records -----------------------------------------------------------------------------


def test_only_approved_proposals_are_searchable(reviewable: Path) -> None:  # noqa: F811
    assert found(reviewable, "fence compost paths", "proposal") == []

    approve_current(reviewable, FENCE_ID)
    approve_current(reviewable, DECISION_ID)
    reject(reviewable, COMPOST_ID, rejection_of(get_proposal(reviewable, COMPOST_ID)))

    records = found(reviewable, "fence compost paths", "proposal")
    assert {p.approved_record.proposal_id for p in records} == {FENCE_ID, DECISION_ID}
    fence = next(p for p in records if p.approved_record.proposal_id == FENCE_ID)
    record = fence.approved_record
    assert (fence.text, fence.segment_id) == (LINES[2][1], f"{GARDEN}:00003")
    assert (record.kind, record.revision, record.reviewer) == ("action", 1, "Rae")
    assert record.values["owner"] == "Dan Fox"
    assert record.human_corrected_fields == []
    assert record.approved_at


def test_an_edit_removes_the_old_revision_until_the_new_one_is_approved(
    reviewable: Path,  # noqa: F811
) -> None:
    approve_current(reviewable, DECISION_ID)
    assert indexed(reviewable) == [("proposal", str(DECISION_ID), 1)]

    edit_proposal(reviewable, DECISION_ID, edit(rationale="Wheelbarrows sink"))
    assert indexed(reviewable) == []
    assert found(reviewable, "gravel paths", "proposal") == []

    approve_current(reviewable, DECISION_ID)
    [passage] = found(reviewable, "wheelbarrows", "proposal")
    assert passage.approved_record.revision == 2
    assert passage.approved_record.human_corrected_fields == ["rationale"]


def test_withdrawing_an_approval_removes_the_record(reviewable: Path) -> None:  # noqa: F811
    approved = approve_current(reviewable, DECISION_ID)

    reject(reviewable, DECISION_ID, rejection_of(approved))

    assert indexed(reviewable) == []
    assert rows(reviewable, "SELECT count(*) FROM search_index WHERE search_index MATCH 'use'") == [
        (0,)
    ]


@pytest.mark.parametrize("revision", [1, 7])
def test_an_index_entry_without_a_valid_approval_is_ignored(
    reviewable: Path,  # noqa: F811
    revision: int,
) -> None:
    if revision != 1:
        approve_current(reviewable, FENCE_ID)
    with connect(reviewable) as connection:
        connection.execute("DELETE FROM search_documents WHERE record_type = 'proposal'")
        connection.executemany(
            "INSERT INTO search_documents (record_type, record_id, source_id, revision, speaker,"
            " body) VALUES (?, ?, ?, ?, '', 'zeppelin')",
            [("proposal", FENCE_ID, GARDEN, revision), ("something else", "x", GARDEN, None)],
        )

    assert search(reviewable, "zeppelin").passages == []


def test_a_changed_approved_record_is_not_used(reviewable: Path) -> None:  # noqa: F811
    approve_current(reviewable, FENCE_ID)
    tamper(reviewable, "evidence_no_update", "UPDATE proposal_evidence SET quote = 'he agreed'")

    with pytest.raises(IntegrityError):
        search(reviewable, "fence")


# --- Consent ----------------------------------------------------------------------


def test_refused_content_is_never_indexed(database: Path) -> None:  # noqa: F811
    store(database, "secret-talk", "The zeppelin lands on Friday.", consent=False)

    assert search(database, "zeppelin").passages == []
    assert b"zeppelin" not in database.read_bytes()


def test_consent_is_checked_again_at_every_search(reviewable: Path) -> None:  # noqa: F811
    approve_current(reviewable, FENCE_ID)
    passages = search(reviewable, "fence").passages
    assert {p.record_type for p in passages} == {"segment", "proposal"}
    require_unchanged(reviewable, passages)

    tamper(reviewable, "sources_no_update", "UPDATE sources SET consent = 0")

    assert search(reviewable, "fence").passages == []
    with pytest.raises(EvidenceChangedError):
        require_unchanged(reviewable, passages)


def test_a_changed_approval_is_noticed(reviewable: Path) -> None:  # noqa: F811
    approve_current(reviewable, FENCE_ID)
    passages = found(reviewable, "fence", "proposal")
    edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill"))

    with pytest.raises(EvidenceChangedError):
        require_unchanged(reviewable, passages)


# --- The index ------------------------------------------------------------------------------------


def test_the_search_connection_cannot_write(database: Path) -> None:  # noqa: F811
    with (
        retrieval._read_only(database) as connection,
        pytest.raises(sqlite3.OperationalError, match="readonly"),
    ):
        connection.execute("DELETE FROM search_documents")


def test_index_and_documents_agree_after_every_kind_of_change(
    reviewable: Path,  # noqa: F811
) -> None:
    approve_current(reviewable, FENCE_ID)
    edit_proposal(reviewable, FENCE_ID, edit(owner="Dan Hill"))
    approve_current(reviewable, FENCE_ID)
    store(reviewable, "tulip-one", "Tulips.")

    with connect(reviewable) as connection:
        # Compares the index with the documents and raises an error if they differ.
        connection.execute(
            "INSERT INTO search_index (search_index, rank) VALUES ('integrity-check', 1)"
        )
        with pytest.raises(sqlite3.IntegrityError):
            connection.execute("UPDATE search_documents SET body = 'x'")


def test_a_failed_upload_leaves_nothing_in_the_index(
    database: Path,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def fail(*_: object) -> None:
        raise sqlite3.OperationalError("disk full")

    monkeypatch.setattr("app.ingestion._record_attempt", fail)
    with pytest.raises(sqlite3.OperationalError):
        store(database, "tulip-one", "Tulips.")

    assert search(database, "tulips").passages == []
