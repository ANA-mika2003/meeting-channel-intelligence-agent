"""The daily job: at DIGEST_TIME in APP_TIMEZONE, make the digest of every channel.

The scheduler only decides when. What happens is the same service that the API calls, so a manual
digest for the same time gives the same result. The scheduler runs inside the API process.
"""

import logging
import sqlite3
from datetime import date, datetime, timedelta

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

from app.config import Settings
from app.digest_runs import generate_digest, list_channels
from app.ingestion import utc_now
from app.proposals import ProcessingError

JOB_ID = "daily-digest"
logger = logging.getLogger(__name__)


def create_scheduler(settings: Settings) -> BackgroundScheduler:
    """Return a scheduler with the daily job. The caller starts it and shuts it down."""
    scheduler = BackgroundScheduler(timezone=settings.app_timezone)
    scheduler.add_job(
        run_due_digests,
        CronTrigger(
            hour=settings.digest_time.hour,
            minute=settings.digest_time.minute,
            timezone=settings.app_timezone,
        ),
        args=(settings,),
        id=JOB_ID,
        max_instances=1,
        # A computer that was asleep runs the job once when it wakes up, however late that is.
        coalesce=True,
        misfire_grace_time=None,
    )
    return scheduler


def next_run(scheduler: BackgroundScheduler | None) -> datetime | None:
    """Return when the daily job runs next, or None if the scheduler is not running."""
    if scheduler is None or not scheduler.running:
        return None
    job = scheduler.get_job(JOB_ID)
    return job.next_run_time if job else None


def latest_slot(now: datetime, settings: Settings) -> datetime:
    """Return the last scheduled time that is not in the future.

    A job that starts late still makes the digest that was due, even after midnight.
    """
    today = now.astimezone(settings.app_timezone).date()
    slot = _slot_on(today, settings)
    return slot if slot <= now else _slot_on(today - timedelta(days=1), settings)


def _slot_on(day: date, settings: Settings) -> datetime:
    return datetime.combine(day, settings.digest_time, tzinfo=settings.app_timezone)


def run_due_digests(settings: Settings) -> None:
    """Make the digest that is due for every channel. One failure does not stop the others."""
    slot = latest_slot(datetime.fromisoformat(utc_now()), settings)
    for channel_id in list_channels(settings.database_path):
        try:
            digest, is_new = generate_digest(
                settings.database_path, settings, channel_id, slot, "schedule"
            )
        except (ProcessingError, sqlite3.Error) as error:
            # The service has stored the reason as well, unless the database itself failed.
            logger.error("The digest of channel %s failed: %s", channel_id, type(error).__name__)
        else:
            state = "was made" if is_new else "existed already"
            logger.info("Digest %s of channel %s %s", digest.digest_id, channel_id, state)
