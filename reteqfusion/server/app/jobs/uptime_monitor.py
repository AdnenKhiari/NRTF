"""
Uptime monitor — runs every N minutes.
For each known device: checks if at least 1 valid message arrived in the window.
Records result to uptime_windows table. Updates is_online status.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta, timezone

from sqlalchemy import text

from app.config import settings
from app.db.engine import AsyncSessionFactory
from app.db.repositories.devices import get_all_devices, record_uptime_window, set_device_offline

log = logging.getLogger(__name__)

_last_check: datetime = datetime.now(timezone.utc)


async def run_uptime_check() -> None:
    global _last_check

    now = datetime.now(timezone.utc)
    window_start = _last_check
    window_end = now
    _last_check = now

    log.info("Running uptime check", extra={
        "window_start": window_start.isoformat(),
        "window_end":   window_end.isoformat(),
    })

    async with AsyncSessionFactory() as db:
        devices = await get_all_devices(db)

        for device in devices:
            device_id = device["device_id"]

            # Count messages in the window
            result = await db.execute(
                text("""
                    SELECT COUNT(*) FROM processed_readings
                    WHERE device_id = :device_id
                      AND ts >= :window_start
                      AND ts < :window_end
                """),
                {"device_id": device_id, "window_start": window_start, "window_end": window_end},
            )
            count = result.scalar_one() or 0
            had_data = count > 0

            await record_uptime_window(
                db, device_id, window_start, window_end, had_data, count
            )

            # Mark device offline / escalate severity based on how long it's been silent
            from app.models.alert import AlertEvent, AlertType, AlertSeverity
            from app.alerting.dispatcher import _persist_alert, _fire_backends

            last_seen = device.get("last_seen")
            if last_seen:
                if last_seen.tzinfo is None:
                    last_seen = last_seen.replace(tzinfo=timezone.utc)
                silent_for = (now - last_seen).total_seconds()

                warn_threshold     = settings.ALERT_DEVICE_OFFLINE_AFTER_SECONDS           # 5 s
                critical_threshold = settings.ALERT_DEVICE_OFFLINE_CRITICAL_AFTER_SECONDS  # 30 s

                if silent_for >= warn_threshold and device["is_online"]:
                    # First transition: mark offline + fire WARNING
                    await set_device_offline(db, device_id)
                    alert = AlertEvent(
                        alert_type=AlertType.DEVICE_OFFLINE,
                        severity=AlertSeverity.WARNING,
                        device_id=device_id,
                        message=f"Device silent for {int(silent_for)}s — no recent message",
                        data={"last_seen": last_seen.isoformat(), "silent_seconds": silent_for},
                        created_at=now,
                    )
                    await _persist_alert(alert)
                    await _fire_backends(alert)
                    log.warning("Device marked offline (warning)", extra={"device_id": device_id})

                elif silent_for >= critical_threshold and not device["is_online"]:
                    # Still offline at 30 s — escalate to CRITICAL
                    alert = AlertEvent(
                        alert_type=AlertType.DEVICE_OFFLINE,
                        severity=AlertSeverity.CRITICAL,
                        device_id=device_id,
                        message=f"Device still offline after {int(silent_for)}s — CRITICAL",
                        data={"last_seen": last_seen.isoformat(), "silent_seconds": silent_for},
                        created_at=now,
                    )
                    await _persist_alert(alert)
                    await _fire_backends(alert)
                    log.warning("Device offline — escalated to CRITICAL", extra={"device_id": device_id})

            from app.metrics.prometheus import uptime_check_runs_total
            uptime_check_runs_total.inc()

        # Update active_devices gauge: count devices seen in last 60 seconds
        from app.metrics.prometheus import active_devices
        cutoff = now - timedelta(seconds=60)
        active_count = sum(
            1 for d in devices
            if d.get("last_seen") and (
                d["last_seen"].replace(tzinfo=timezone.utc)
                if d["last_seen"].tzinfo is None
                else d["last_seen"]
            ) >= cutoff
        )
        active_devices.set(active_count)
