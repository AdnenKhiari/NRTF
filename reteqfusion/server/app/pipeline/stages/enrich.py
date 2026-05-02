from __future__ import annotations

import logging
from datetime import datetime, timezone

from app.pipeline.base import PipelineContext, Stage
from app.core.gap_detector import gap_detector

log = logging.getLogger(__name__)


class EnrichStage(Stage):
    """
    Adds server-side context to the reading:
      - received_at (ingestion timestamp)
      - latency_ms (device_timestamp → server_timestamp delta)
      - seq_id gap detection
    Also upserts the device registry entry.
    """

    async def process(self, ctx: PipelineContext) -> PipelineContext:
        if ctx.reading is None:
            return ctx

        now = datetime.now(timezone.utc)

        # Ingestion timestamp
        ctx.reading.received_at = now

        # Latency: wall-clock difference between device time and server ingestion
        try:
            device_ts = ctx.reading.timestamp
            if device_ts.tzinfo is None:
                device_ts = device_ts.replace(tzinfo=timezone.utc)
            delta_ms = int((now - device_ts).total_seconds() * 1000)
            ctx.reading.latency_ms = max(0, delta_ms)
        except Exception:
            ctx.reading.latency_ms = None

        # Gap detection
        gap = gap_detector.check(ctx.device_id, ctx.reading.seq_id)
        if gap:
            ctx.gap_description = gap
            ctx.metadata["gap_detected"] = True

        return ctx
