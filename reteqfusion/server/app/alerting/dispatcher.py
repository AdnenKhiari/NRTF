"""
Alert dispatcher — evaluates rules and fans out to all registered backends.
Also persists alert events to the DB and updates Prometheus counters.
"""
from __future__ import annotations

import logging

from app.alerting.backends.base import AlertBackend
from app.alerting.rules import ALL_RULES
from app.models.alert import AlertEvent
from app.pipeline.base import PipelineContext

log = logging.getLogger(__name__)

_backends: list[AlertBackend] = []


def register_backend(backend: AlertBackend) -> None:
    _backends.append(backend)
    log.info(f"Alert backend registered: {backend.name}")


async def dispatch_alerts(ctx: PipelineContext) -> None:
    """
    Post-pipeline hook: evaluate all rules, fire matching alerts to all backends.
    Called by the pipeline orchestrator after every processed message.
    """
    if not ctx.should_alert:
        return

    for rule_fn in ALL_RULES:
        event = rule_fn(ctx)
        if event is None:
            continue

        await _persist_alert(event)
        await _fire_backends(event)

        from app.metrics.prometheus import alerts_fired_total
        alerts_fired_total.labels(
            alert_type=event.alert_type.value,
            severity=event.severity.value,
        ).inc()


async def _fire_backends(event: AlertEvent) -> None:
    for backend in _backends:
        try:
            await backend.send(event)
        except Exception as exc:
            log.error(
                "Alert backend error",
                extra={"backend": backend.name, "error": str(exc)},
            )


async def _persist_alert(event: AlertEvent) -> None:
    from app.db.engine import AsyncSessionFactory
    from sqlalchemy import text
    import json as _json

    async with AsyncSessionFactory() as db:
        try:
            async with db.begin():
                await db.execute(
                    text("""
                        INSERT INTO alert_events (created_at, device_id, alert_type, severity, message, data)
                        VALUES (:created_at, :device_id, :alert_type, :severity, :message, CAST(:data AS jsonb))
                    """),
                    {
                        "created_at": event.created_at,
                        "device_id":  event.device_id,
                        "alert_type": event.alert_type.value,
                        "severity":   event.severity.value,
                        "message":    event.message,
                        "data":       _json.dumps(event.data) if event.data else "{}",
                    },
                )
        except Exception:
            log.exception("Failed to persist alert event for device=%s", event.device_id)
