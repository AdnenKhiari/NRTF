from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from app.pipeline.base import PipelineContext, Stage
from app.db.engine import AsyncSessionFactory
from app.db.repositories.readings import insert_processed_reading
from app.db.repositories.devices import upsert_device, increment_gap_count

log = logging.getLogger(__name__)

# In-memory set of recently-seen device IDs — updated per-message so the
# active_devices gauge is near-real-time without querying the DB every message.
_recently_seen: dict[str, datetime] = {}
_ACTIVE_WINDOW = timedelta(minutes=1)


class PersistStage(Stage):
    """
    Writes the processed reading to TimescaleDB (processed_readings table).
    Also maintains the device registry and records gap counts.
    """

    async def process(self, ctx: PipelineContext) -> PipelineContext:
        if ctx.reading is None or not ctx.should_persist:
            return ctx

        async with AsyncSessionFactory() as db:
            try:
                await insert_processed_reading(db, ctx.reading)

                await upsert_device(
                    db,
                    device_id=ctx.device_id,
                    last_seen=ctx.reading.received_at,
                    last_seq_id=ctx.reading.seq_id,
                    is_online=True,
                )

                if ctx.gap_description:
                    await increment_gap_count(db, ctx.device_id)

                # Update in-memory active-devices set and refresh gauge
                now = ctx.reading.received_at or datetime.now(timezone.utc)
                _recently_seen[ctx.device_id] = now
                cutoff = now - _ACTIVE_WINDOW
                active = sum(1 for ts in _recently_seen.values() if ts >= cutoff)
                from app.metrics.prometheus import active_devices
                active_devices.set(active)

            except Exception as exc:
                log.error(
                    "DB persist failure",
                    extra={"device_id": ctx.device_id, "error": str(exc)},
                )
                # Don't re-raise — downstream stages (alerting, SSE) should still run

        return ctx
