"""
APScheduler setup — AsyncIOScheduler for all background jobs.
Jobs are registered at startup and run in the asyncio event loop.
"""
from __future__ import annotations

import logging

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings

log = logging.getLogger(__name__)

scheduler = AsyncIOScheduler(timezone="UTC")


def register_jobs() -> None:
    from app.jobs.uptime_monitor import run_uptime_check
    from app.jobs.kpi import run_kpi_job
    from app.jobs.analysis import run_analysis_job
    from app.jobs.training import run_training_job

    scheduler.add_job(
        run_uptime_check,
        trigger=IntervalTrigger(seconds=settings.UPTIME_CHECK_INTERVAL_SECONDS),
        id="uptime_monitor",
        name="Device Uptime Monitor",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.add_job(
        run_kpi_job,
        trigger=IntervalTrigger(seconds=settings.KPI_JOB_INTERVAL_SECONDS),
        id="kpi_aggregation",
        name="KPI Aggregation",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.add_job(
        run_analysis_job,
        trigger=IntervalTrigger(hours=settings.ANALYSIS_JOB_INTERVAL_HOURS),
        id="data_analysis",
        name="Unsupervised Data Analysis",
        replace_existing=True,
        max_instances=1,
    )

    scheduler.add_job(
        run_training_job,
        trigger=IntervalTrigger(hours=settings.TRAINING_JOB_INTERVAL_HOURS),
        id="model_training",
        name="AI Model Training",
        replace_existing=True,
        max_instances=1,
    )

    log.info("Background jobs registered.", extra={"count": len(scheduler.get_jobs())})
