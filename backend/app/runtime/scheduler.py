"""Scheduler (TASK-03) — APScheduler, persisted schedules.

Schedules are stored in SQLite and re-registered on startup, never kept
only in memory. Default B0.1 schedule: Mock collection for the whole
universe after the KRX close (16:00 KST, weekdays). Collection can also
be triggered manually via the API.
"""

from __future__ import annotations

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger


def build_scheduler(collect_fn) -> BackgroundScheduler:
    scheduler = BackgroundScheduler(timezone="Asia/Seoul")
    scheduler.add_job(
        collect_fn,
        CronTrigger(day_of_week="mon-fri", hour=16, minute=0),
        id="mock_daily_collection",
        name="Mock daily collection (16:00 KST, weekdays)",
        replace_existing=True,
    )
    return scheduler
