"""
KPI aggregation job — runs every N minutes.
Computes per-device KPIs over the last interval and writes to kpi_snapshots.
These are consumed by Grafana for the KPI dashboard panels.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.config import settings
from app.db.engine import AsyncSessionFactory
from app.db.repositories.devices import get_all_devices

log = logging.getLogger(__name__)


async def run_kpi_job() -> None:
    now = datetime.now(timezone.utc)
    period_start = now - timedelta(seconds=settings.KPI_JOB_INTERVAL_SECONDS)

    log.info("Running KPI aggregation", extra={"period_start": period_start.isoformat()})

    async with AsyncSessionFactory() as db:
        devices = await get_all_devices(db)

        for device in devices:
            device_id = device["device_id"]

            result = await db.execute(
                text("""
                    SELECT
                        AVG(temperature_c)  AS avg_temperature_c,
                        AVG(humidity_pct)   AS avg_humidity_pct,
                        AVG(gas_pct)        AS avg_gas_pct,
                        AVG(voc_index)      AS avg_voc_index,
                        SUM(CASE WHEN anomaly_flag THEN 1 ELSE 0 END) AS anomaly_count,
                        COUNT(*)            AS msg_count
                    FROM processed_readings
                    WHERE device_id = :device_id
                      AND ts >= :period_start
                      AND ts < :period_end
                """),
                {"device_id": device_id, "period_start": period_start, "period_end": now},
            )

            row = result.one_or_none()
            if not row or row.msg_count == 0:
                continue

            # Uptime for this window
            uptime_result = await db.execute(
                text("""
                    SELECT
                        COUNT(*) FILTER (WHERE had_data) * 100.0 / NULLIF(COUNT(*), 0) AS uptime_pct
                    FROM uptime_windows
                    WHERE device_id = :device_id
                      AND window_start >= :period_start
                """),
                {"device_id": device_id, "period_start": period_start},
            )
            uptime_row = uptime_result.one_or_none()
            uptime_pct = float(uptime_row[0]) if uptime_row and uptime_row[0] is not None else None

            from app.core.gap_detector import gap_detector
            gap_count = gap_detector.get_gap_count(device_id)

            await db.execute(
                text("""
                    INSERT INTO kpi_snapshots (
                        computed_at, device_id, period_start, period_end,
                        avg_temperature_c, avg_humidity_pct,
                        avg_gas_pct, avg_voc_index,
                        anomaly_count, gap_count, msg_count, uptime_pct
                    ) VALUES (
                        :computed_at, :device_id, :period_start, :period_end,
                        :avg_temperature_c, :avg_humidity_pct,
                        :avg_gas_pct, :avg_voc_index,
                        :anomaly_count, :gap_count, :msg_count, :uptime_pct
                    )
                """),
                {
                    "computed_at":       now,
                    "device_id":         device_id,
                    "period_start":      period_start,
                    "period_end":        now,
                    "avg_temperature_c": row.avg_temperature_c,
                    "avg_humidity_pct":  row.avg_humidity_pct,
                    "avg_gas_pct":       row.avg_gas_pct,
                    "avg_voc_index":     row.avg_voc_index,
                    "anomaly_count":     row.anomaly_count or 0,
                    "gap_count":         gap_count,
                    "msg_count":         row.msg_count,
                    "uptime_pct":        uptime_pct,
                },
            )
            await db.commit()

            log.info("KPI snapshot written", extra={"device_id": device_id, "msg_count": row.msg_count})
