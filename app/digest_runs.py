"""Making, storing and showing digests. The scheduler and the API both use this service.

A digest is identified by its channel, local day and slot. Making it a second time returns the
stored one, also when two processes try at the same moment. One that was made by hand is a preview:
the scheduled digest is made all the same.
"""

import json
import re
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path
from typing import Literal

from app.config import Settings
from app.db import connect, transaction
from app.digest import LIMITS, Window, build_digest
from app.ingestion import utc_now
from app.proposals import ProcessingError, require_consent
from app.schemas import (
    Digest,
    DigestContent,
    DigestItem,
    DigestOutcome,
    DigestRun,
    DigestSummary,
    Page,
)

StartedBy = Literal["schedule", "manual"]
HEADINGS = {
    "moved": "Things that moved",
    "needs_attention": "Needs attention",
    "to_decide": "To decide",
}


class ChannelNotFoundError(ProcessingError):
    """No stored source belongs to this channel."""


class InvalidRunTimeError(ProcessingError):
    """A digest was requested for a time that cannot be used."""


def generate_digest(
    database_path: Path,
    settings: Settings,
    channel_id: str,
    run_at: datetime | None = None,
    started_by: StartedBy = "manual",
) -> tuple[Digest, bool]:
    """Make the digest of one channel as of ``run_at``, or return the one that exists already.

    ``run_at`` is the clock: the digest covers that local day up to this second. The second value
    returned tells whether the digest is new. An existing digest is never made again, so approvals
    that came later do not change it.

    Raises:
        ChannelNotFoundError: nothing is stored for this channel.
        InvalidRunTimeError: ``run_at`` has no offset or is in the future.
        IntegrityError: a selected record was changed outside this application. Nothing is stored
            except the failure itself.
    """
    now = datetime.fromisoformat(utc_now())
    run_at = now if run_at is None else run_at
    if run_at.tzinfo is None:
        raise InvalidRunTimeError("the time of a digest needs a UTC offset")
    if run_at > now:
        raise InvalidRunTimeError("a digest cannot be made for a time that has not come yet")
    window = Window.until(run_at.replace(microsecond=0), settings.app_timezone)
    try:
        # The write lock is taken before looking for an existing digest, so of two processes one
        # waits and then finds what the other has stored. No approval can happen in between either.
        with connect(database_path) as connection, transaction(connection):
            name = _find_channel_name(connection, channel_id)
            digest_id = _find_existing(connection, channel_id, window, started_by)
            is_new = digest_id is None
            if digest_id is None:
                content = build_digest(connection, channel_id, window)
                digest_id = _store(
                    connection, channel_id, name, window, settings, started_by, content
                )
            outcome = DigestOutcome.CREATED if is_new else DigestOutcome.DUPLICATE
            reason = "" if is_new else "this channel, day and slot already have a digest"
            _record_run(
                connection, channel_id, window, started_by, outcome, reason, digest_id=digest_id
            )
            return _load(connection, digest_id), is_new
    except ChannelNotFoundError:
        raise
    except (ProcessingError, sqlite3.Error) as error:
        reason = str(error) if isinstance(error, ProcessingError) else "the database failed"
        with connect(database_path) as connection, transaction(connection):
            _record_run(connection, channel_id, window, started_by, DigestOutcome.FAILED, reason)
        raise


def list_channels(database_path: Path) -> list[str]:
    """Return the IDs of all channels that a stored chat or meeting belongs to."""
    with connect(database_path) as connection:
        rows = connection.execute(
            "SELECT channel_id FROM chat_channels UNION SELECT channel_id FROM sources"
            " WHERE channel_id IS NOT NULL ORDER BY 1"
        )
        return [row[0] for row in rows]


def _find_channel_name(connection: sqlite3.Connection, channel_id: str) -> str:
    """Return the name from the latest chat export, or the ID if only meetings are stored."""
    row = connection.execute(
        "SELECT c.name FROM chat_channels AS c JOIN sources AS s ON s.source_id = c.source_id"
        " WHERE c.channel_id = ? ORDER BY s.ingested_at DESC, s.source_id LIMIT 1",
        (channel_id,),
    ).fetchone()
    if row is not None:
        return row["name"]
    known = "SELECT 1 FROM sources WHERE channel_id = ? LIMIT 1"
    if connection.execute(known, (channel_id,)).fetchone() is None:
        raise ChannelNotFoundError("No stored source belongs to this channel.")
    return channel_id


def _key(channel_id: str, window: Window) -> dict[str, str]:
    """What identifies a digest. A slot such as 18:00:00+05:30 contains the UTC offset."""
    return {
        "channel_id": channel_id,
        "local_date": window.local_date.isoformat(),
        "slot": window.cutoff.isoformat(timespec="seconds").partition("T")[2],
    }


def _find_existing(
    connection: sqlite3.Connection, channel_id: str, window: Window, started_by: StartedBy
) -> int | None:
    """Return the scheduled digest or, for a manual run only, an earlier manual one."""
    row = connection.execute(
        "SELECT digest_id FROM digests"
        " WHERE channel_id = :channel_id AND local_date = :local_date AND slot = :slot"
        " AND started_by IN ('schedule', :started_by) ORDER BY started_by = 'schedule' DESC",
        _key(channel_id, window) | {"started_by": started_by},
    ).fetchone()
    return row["digest_id"] if row else None


def _store(
    connection: sqlite3.Connection,
    channel_id: str,
    channel_name: str,
    window: Window,
    settings: Settings,
    started_by: StartedBy,
    content: DigestContent,
) -> int:
    digest_id = connection.execute(
        "INSERT INTO digests (channel_id, channel_name, local_date, slot, timezone, starts_at,"
        " cutoff, started_by, created_at, left_out_json) VALUES (:channel_id, :channel_name,"
        " :local_date, :slot, :timezone, :starts_at, :cutoff, :started_by, :created_at, :left_out)",
        _key(channel_id, window)
        | {
            "channel_name": channel_name,
            "timezone": settings.app_timezone.key,
            "starts_at": window.start.isoformat(),
            "cutoff": window.cutoff.isoformat(),
            "started_by": started_by,
            "created_at": utc_now(),
            "left_out": json.dumps(content.left_out),
        },
    ).lastrowid
    connection.executemany(
        "INSERT INTO digest_items (digest_id, section, position, proposal_id, revision, item_json)"
        " VALUES (?, ?, ?, ?, ?, ?)",
        [
            (digest_id, section, n, item.proposal_id, item.revision, item.model_dump_json())
            for section in LIMITS
            for n, item in enumerate(getattr(content, section), start=1)
        ],
    )
    return digest_id


def _record_run(
    connection: sqlite3.Connection,
    channel_id: str,
    window: Window,
    started_by: StartedBy,
    outcome: DigestOutcome,
    reason: str,
    digest_id: int | None = None,
) -> None:
    connection.execute(
        "INSERT INTO digest_runs"
        " (ran_at, started_by, channel_id, local_date, slot, outcome, reason, digest_id) VALUES"
        " (:ran_at, :started_by, :channel_id, :local_date, :slot, :outcome, :reason, :digest_id)",
        _key(channel_id, window)
        | {
            "ran_at": utc_now(),
            "started_by": started_by,
            "outcome": outcome,
            "reason": reason,
            "digest_id": digest_id,
        },
    )


# --- Reading --------------------------------------------------------------------------------------


def get_digest(database_path: Path, digest_id: int) -> Digest | None:
    """Return a stored digest.

    Raises:
        ConsentMissingError: a cited source has no valid consent any more.
    """
    with connect(database_path) as connection:
        known = "SELECT 1 FROM digests WHERE digest_id = ?"
        if connection.execute(known, (digest_id,)).fetchone() is None:
            return None
        return _load(connection, digest_id)


def _load(connection: sqlite3.Connection, digest_id: int) -> Digest:
    row = dict(
        connection.execute("SELECT * FROM digests WHERE digest_id = ?", (digest_id,)).fetchone()
    )
    sections: dict[str, list[DigestItem]] = defaultdict(list)
    for section, item_json in connection.execute(
        "SELECT section, item_json FROM digest_items WHERE digest_id = ? ORDER BY position",
        (digest_id,),
    ):
        sections[section].append(DigestItem.model_validate_json(item_json))
    for source_id in {item.source_id for items in sections.values() for item in items}:
        require_consent(connection, source_id)
    content = DigestContent(
        **{name: sections[name] for name in LIMITS}, left_out=json.loads(row["left_out_json"])
    )
    return Digest(**row, content=content, notes=_notes(content))


def _notes(content: DigestContent) -> list[str]:
    """Say honestly where the digest has fewer items than usual, or leaves some out."""
    counts = {name: len(getattr(content, name)) for name in LIMITS}
    notes = []
    if not any(counts.values()):
        notes.append("No approved record of this channel and day existed at the cutoff.")
    elif counts != LIMITS:
        found, usual = ("/".join(map(str, numbers.values())) for numbers in (counts, LIMITS))
        notes.append(f"This digest has {found} items instead of {usual}. Nothing was added.")
    if left_out := sum(content.left_out.values()):
        notes.append(f"Approved records of this day that are not shown: {left_out}.")
    return notes


def list_digests(
    database_path: Path, limit: int, before: int, channel_id: str | None = None
) -> Page[DigestSummary]:
    """Return stored digests without their items, newest first."""
    with connect(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM digests WHERE digest_id < :before"
            " AND (:channel_id IS NULL OR channel_id = :channel_id)"
            " ORDER BY digest_id DESC LIMIT :limit",
            {"before": before, "channel_id": channel_id, "limit": limit + 1},
        ).fetchall()
    items = [DigestSummary.model_validate(dict(row)) for row in rows[:limit]]
    return Page(items=items, next_cursor=items[-1].digest_id if len(rows) > limit else None)


def list_runs(database_path: Path, limit: int, before: int) -> Page[DigestRun]:
    """Return the log of digest runs, newest first."""
    with connect(database_path) as connection:
        rows = connection.execute(
            "SELECT * FROM digest_runs WHERE run_id < ? ORDER BY run_id DESC LIMIT ?",
            (before, limit + 1),
        ).fetchall()
    items = [DigestRun.model_validate(dict(row)) for row in rows[:limit]]
    return Page(items=items, next_cursor=items[-1].run_id if len(rows) > limit else None)


def render_markdown(digest: Digest) -> str:
    """Return the digest as a Markdown file in which every line cites its sources."""
    lines = [
        f"# Daily digest: {_escape(digest.channel_name)}, {digest.local_date}",
        "",
        f"Covers {digest.starts_at} to {digest.cutoff} ({_escape(digest.timezone)})."
        " Approved records only.",
    ]
    for name, heading in HEADINGS.items():
        lines += ["", f"## {heading}", ""]
        items = getattr(digest.content, name)
        lines += [line for n, item in enumerate(items, start=1) for line in _render_item(n, item)]
        if not items:
            lines.append("Nothing.")
    if digest.notes:
        lines += ["", "## Notes", "", *(f"- {note}" for note in digest.notes)]
    return "\n".join(lines) + "\n"


def _render_item(number: int, item: DigestItem) -> list[str]:
    lines = [f"{number}. {_escape(item.text)}"]
    for entry in item.evidence:
        lines.append(
            f"   - Source: {_escape(item.source_title)}, {_escape(entry.speaker)},"
            f" {entry.timestamp}, `{entry.segment_id}`: “{_escape(entry.quote)}”"
        )
    approval = f"   - Approved by {_escape(item.reviewer)} at {item.approved_at}"
    if item.human_corrected_fields:
        approval += f". Corrected by a reviewer: {_escape(', '.join(item.human_corrected_fields))}"
    return [*lines, approval]


def _escape(text: str) -> str:
    """Keep source text on one line and without effect, so that it cannot fake a line or a link."""
    return re.sub(r"([\\`*_{}\[\]<>()#|~!&])", r"\\\1", " ".join(text.split()))
