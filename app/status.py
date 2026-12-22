"""A summary for the overview page: configuration without secrets, and counts."""

from datetime import datetime
from pathlib import Path

from app import __version__
from app.config import Settings
from app.db import connect
from app.digest_runs import list_channels
from app.schemas import ProposalStatus, SystemStatus


def read_status(
    database_path: Path, settings: Settings, next_digest_at: datetime | None
) -> SystemStatus:
    """Return what is configured and stored. Asks neither the model nor the tracker."""
    with connect(database_path) as connection:
        counts = connection.execute(
            "SELECT (SELECT count(*) FROM sources) AS sources,"
            " (SELECT count(*) FROM digests) AS digests,"
            " (SELECT count(*) FROM execution_jobs WHERE status IN ('queued', 'failed'))"
            "  AS unfinished_writes,"
            " (SELECT count(*) FROM execution_jobs WHERE status = 'succeeded') AS tracker_writes"
        ).fetchone()
        by_status = dict(
            connection.execute("SELECT status, count(*) FROM proposals GROUP BY status").fetchall()
        )
    return SystemStatus(
        version=__version__,
        model=settings.model_id,
        model_configured=settings.gemini_api_key is not None,
        timezone=settings.app_timezone.key,
        digest_time=f"{settings.digest_time:%H:%M}",
        next_digest_at=next_digest_at.isoformat() if next_digest_at else None,
        channels=list_channels(database_path),
        proposals={status: by_status.get(status.value, 0) for status in ProposalStatus},
        **dict(counts),
    )
