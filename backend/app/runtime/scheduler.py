"""Scheduler (TASK-03, WO-MSP-0002 F05) — APScheduler, persisted schedules.

Schedules live in the SQLite ``schedules`` table and are re-registered on
every startup, so they survive process restarts (never memory-only).
The default Mock daily collection (16:00 KST, weekdays) is seeded into
the table on first start; operators may edit/disable rows and the next
startup honours the stored state. ``last_run_at`` is recorded on each run.
"""

from __future__ import annotations

import logging
from datetime import UTC, datetime

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger

logger = logging.getLogger(__name__)

DEFAULT_SCHEDULE_ID = "mock_daily_collection"
DEFAULT_CRON = "0 16 * * mon-fri"  # 16:00 KST, weekdays


def _make_runner(collect_fn, store=None):
    """Job callable: record last_run_at, then collect the target provider."""

    def _run(schedule_id: str, target: str) -> None:
        if store is not None:
            store.meta_execute(
                "UPDATE schedules SET last_run_at = ? WHERE schedule_id = ?",
                (datetime.now(UTC).isoformat(), schedule_id),
            )
        collect_fn(target)

    return _run


def build_scheduler(collect_fn, store=None) -> BackgroundScheduler:
    """Build the scheduler, restoring persisted schedules from ``store``.

    ``collect_fn`` is invoked with the schedule target (provider name).
    Without a store (unit contexts) only the default job is registered.
    """
    scheduler = BackgroundScheduler(timezone="Asia/Seoul")

    _run = _make_runner(collect_fn, store)

    rows = []
    if store is not None:
        store.meta_execute(
            """INSERT OR IGNORE INTO schedules
               (schedule_id, job_type, cron_expr, target, enabled)
               VALUES (?, 'collection', ?, 'mock', 1)""",
            (DEFAULT_SCHEDULE_ID, DEFAULT_CRON),
        )
        rows = store.meta_query(
            "SELECT schedule_id, job_type, cron_expr, target, enabled FROM schedules"
        )
    if not rows:
        rows = [
            {
                "schedule_id": DEFAULT_SCHEDULE_ID,
                "job_type": "collection",
                "cron_expr": DEFAULT_CRON,
                "target": "mock",
                "enabled": 1,
            }
        ]
    for row in rows:
        row = dict(row)
        if not row["enabled"]:
            continue
        try:
            trigger = CronTrigger.from_crontab(row["cron_expr"], timezone="Asia/Seoul")
        except ValueError:
            logger.exception(
                "invalid cron_expr %r for schedule %s; skipping",
                row["cron_expr"],
                row["schedule_id"],
            )
            continue
        scheduler.add_job(
            _run,
            trigger,
            args=[row["schedule_id"], row["target"] or "mock"],
            id=row["schedule_id"],
            name=f"{row['job_type']} ({row['cron_expr']} KST)",
            replace_existing=True,
        )
    return scheduler
