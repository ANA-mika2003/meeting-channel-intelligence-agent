"""Finding passages for a question with SQLite full-text search. Nothing here can write.

Two kinds of records are searchable: every segment of a consented source, which is a spoken turn or
a stored chat message, and every proposal in its approved revision. The services that store them
also index them, in the same transaction. A search nevertheless checks again that each hit is still
eligible, so an outdated index entry is never used.
"""

import re
import sqlite3
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import datetime, timedelta
from pathlib import Path

from app.approval import verify_integrity
from app.db import connect
from app.ingestion import format_offset
from app.proposals import ProcessingError, load_proposal
from app.schemas import ApprovedRecord, Passage, RankedSource, SearchResult

MAX_PASSAGES = 20
MIN_SOURCES = 3  # represented by their best passage, even if it is not among the first ones
MAX_TERMS = 32
MAX_PASSAGE_CHARACTERS = 1000
# How much a match in each column counts: the text itself, the speaker's name, neighbouring turns.
COLUMN_WEIGHTS = (1.0, 0.5, 0.2)

# Payload fields that say nothing beyond what a passage shows anyway.
NOT_SHOWN = {
    "kind",
    "speaker",
    "stated_by",
    "author",
    "confidence",
    "owner_named",
    "open_questions",
}

# Words that say nothing about the topic of a question. The index itself keeps every word.
QUESTION_WORDS = frozenset(
    ("a", "about", "all", "am", "an", "and", "any", "are", "as", "at", "be", "been", "but", "by")
    + ("can", "could", "did", "do", "does", "for", "from", "get", "had", "has", "have", "he", "her")
    + (
        "him",
        "his",
        "how",
        "i",
        "if",
        "in",
        "is",
        "it",
        "its",
        "let",
        "me",
        "my",
        "no",
        "not",
        "of",
    )
    + ("on", "or", "our", "she", "should", "so", "that", "the", "their", "them", "then", "there")
    + ("they", "this", "to", "us", "was", "we", "were", "what", "when", "where", "which", "who")
    + ("whom", "whose", "why", "will", "with", "would", "you", "your")
)

# The only definition of what may be used. Unknown kinds of records are not eligible.
_ELIGIBLE = """
    JOIN sources AS s ON s.source_id = d.source_id AND s.consent = 1
    LEFT JOIN proposals AS p
        ON d.record_type = 'proposal' AND p.proposal_id = CAST(d.record_id AS INTEGER)
    WHERE NOT EXISTS (
            SELECT 1 FROM chat_channels AS c WHERE c.source_id = s.source_id AND c.consent <> 1)
        AND (d.record_type = 'segment'
        OR (d.record_type = 'proposal' AND p.status = 'approved'
            AND p.current_revision = d.revision))"""


class EvidenceChangedError(ProcessingError):
    """A passage in use is no longer eligible, for example because its approval was withdrawn."""


@contextmanager
def _read_only(database_path: Path) -> Iterator[sqlite3.Connection]:
    """Open a connection that sees one consistent state and refuses every write."""
    with connect(database_path) as connection:
        connection.execute("PRAGMA query_only = ON")
        connection.execute("BEGIN")
        yield connection


def search_terms(question: str) -> list[str]:
    """Return the distinct topic words of a question, in order, without punctuation.

    Single letters are left out: the "s" of "client's" would match every "it's".
    """
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", question).casefold())
    return [
        word
        for word in dict.fromkeys(words)
        if word not in QUESTION_WORDS and (len(word) > 1 or word.isdigit())
    ][:MAX_TERMS]


def search(database_path: Path, question: str) -> SearchResult:
    """Return the best passages and the distinct sources they come from, best first.

    Any shared word is a match, and BM25 ranks rare words and short passages higher. The result
    holds the best MAX_PASSAGES passages. If those cover fewer than MIN_SOURCES sources, the best
    passage of the next sources is added, so one long meeting cannot hide all others.

    With *m* matches this takes O(m log m) time for ranking them, plus one indexed lookup for each
    of the few returned passages. *m* can grow with the number of stored records.
    """
    terms = search_terms(question)
    if not terms:
        return SearchResult(sources=[], passages=[])
    # Quoting turns every term into plain text, so nothing in a question can act as FTS5 syntax.
    query = " OR ".join(f'"{term}"' for term in terms)
    with _read_only(database_path) as connection:
        hits = connection.execute(
            f"""
            WITH hits AS MATERIALIZED (
                SELECT d.*, s.title, s.started_at, bm25(search_index, ?, ?, ?) AS score
                FROM search_index JOIN search_documents AS d ON d.document_id = search_index.rowid
                {_ELIGIBLE} AND search_index MATCH ?
            ), ranked AS (
                SELECT *, row_number() OVER (ORDER BY score, document_id) AS position,
                    row_number() OVER (
                        PARTITION BY source_id ORDER BY score, document_id
                    ) AS position_in_source
                FROM hits
            )
            SELECT * FROM ranked WHERE position <= ? OR position_in_source = 1
            ORDER BY position LIMIT ?
            """,  # noqa: S608 (fixed text only)
            (*COLUMN_WEIGHTS, query, MAX_PASSAGES, MAX_PASSAGES + MIN_SOURCES),
        ).fetchall()
        passages: list[Passage] = []
        # The source of a chat passage is the single message, not the whole export.
        sources: dict[tuple[str, str | None], str] = {}
        for hit in hits:
            if len(passages) >= MAX_PASSAGES and len({s for s, _ in sources}) >= MIN_SOURCES:
                break
            passage = _load_passage(connection, hit, len(passages) + 1, terms)
            sources.setdefault((passage.source_id, passage.message_id), passage.source_title)
            passages.append(passage)
    return SearchResult(
        sources=[
            RankedSource(rank=rank, source_id=source_id, message_id=message_id, title=title)
            for rank, ((source_id, message_id), title) in enumerate(sources.items(), start=1)
        ],
        passages=passages,
    )


def require_unchanged(database_path: Path, passages: Sequence[Passage]) -> None:
    """Check that all passages are still eligible, in the same revision.

    Raises:
        EvidenceChangedError: consent or an approval no longer applies.
    """
    with _read_only(database_path) as connection:
        for passage in passages:
            record = passage.approved_record
            found = connection.execute(
                f"SELECT 1 FROM search_documents AS d {_ELIGIBLE}"  # noqa: S608 (fixed text only)
                " AND d.record_type = ? AND d.record_id = ? AND d.revision IS ?",
                (
                    passage.record_type,
                    str(record.proposal_id) if record else passage.segment_id,
                    record.revision if record else None,
                ),
            ).fetchone()
            if found is None:
                raise EvidenceChangedError("the evidence changed in the meantime; ask again")


def _load_passage(
    connection: sqlite3.Connection, hit: sqlite3.Row, rank: int, terms: Sequence[str]
) -> Passage:
    """Read text, speaker and time from the stored source, not from the index."""
    record = None
    segment_id, quote = hit["record_id"], None
    if hit["record_type"] == "proposal":
        record, segment_id, quote = _load_record(connection, int(hit["record_id"]))
    segment = connection.execute(
        "SELECT s.*, m.channel_id, m.message_id, m.sent_at, c.name AS channel_name"
        " FROM segments AS s LEFT JOIN chat_messages AS m USING (segment_id)"
        " LEFT JOIN chat_channels AS c"
        "  ON c.source_id = m.source_id AND c.channel_id = m.channel_id WHERE s.segment_id = ?",
        (segment_id,),
    ).fetchone()
    offset = timedelta(seconds=segment["start_seconds"])
    spoken_at = (
        segment["sent_at"] or (datetime.fromisoformat(hit["started_at"]) + offset).isoformat()
    )
    is_message = segment["message_id"] is not None
    return Passage(
        rank=rank,
        score=round(hit["score"], 4),
        record_type=hit["record_type"],
        source_id=hit["source_id"],
        source_title=f"Chat channel {segment['channel_name']}" if is_message else hit["title"],
        segment_id=segment_id,
        timestamp=spoken_at if is_message else format_offset(segment["start_seconds"]),
        spoken_at=spoken_at,
        speaker=segment["speaker"],
        text=_excerpt(quote or segment["text"], terms),
        channel_id=segment["channel_id"],
        message_id=segment["message_id"],
        approved_record=record,
    )


def _load_record(
    connection: sqlite3.Connection, proposal_id: int
) -> tuple[ApprovedRecord, str, str]:
    """Return an approved record with the segment and the quote it is based on."""
    verify_integrity(connection, proposal_id)
    proposal = load_proposal(connection, proposal_id)
    if proposal is None:  # impossible within one read transaction
        raise EvidenceChangedError("an approved record disappeared")
    review = next(
        review
        for review in reversed(proposal.reviews)
        if review.decision == "approved" and review.revision == proposal.revision
    )
    main = next(entry for entry in proposal.evidence if entry.field == "evidence")
    values = {
        name: ", ".join(value) if isinstance(value, list) else value
        for name, value in proposal.payload.model_dump(exclude=NOT_SHOWN).items()
        if value
    }
    record = ApprovedRecord(
        proposal_id=proposal_id,
        revision=proposal.revision,
        kind=proposal.kind,
        values=values,
        human_corrected_fields=proposal.human_corrected_fields,
        reviewer=review.reviewer,
        approved_at=review.decided_at,
    )
    return record, main.segment_id, main.quote


def _excerpt(text: str, terms: Sequence[str]) -> str:
    """Return the text, or a literal part of a very long one around the first term found in it."""
    if len(text) <= MAX_PASSAGE_CHARACTERS:
        return text
    found = re.search("|".join(rf"\b{re.escape(term[:5])}" for term in terms), text, re.IGNORECASE)
    start = max(0, (found.start() if found else 0) - MAX_PASSAGE_CHARACTERS // 4)
    return text[start : start + MAX_PASSAGE_CHARACTERS].strip()
