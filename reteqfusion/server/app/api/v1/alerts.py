"""
Prometheus Alertmanager webhook receiver.

Alertmanager POSTs resolved/firing alerts here — we log them and
push them through the existing alerting dispatcher as structured log entries.
"""
from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Request, Response

from app.models.alert import AlertEvent, AlertSeverity, AlertType

log = logging.getLogger(__name__)

router = APIRouter(prefix="/alerts", tags=["alerts"])

_SEVERITY_MAP = {
    "critical": AlertSeverity.CRITICAL,
    "warning":  AlertSeverity.WARNING,
    "info":     AlertSeverity.INFO,
}


@router.post("/prometheus", status_code=204)
async def receive_prometheus_alerts(request: Request) -> Response:
    """
    Webhook endpoint for Prometheus Alertmanager.
    Receives firing/resolved alert groups and fans them through
    the existing alerting backends (structured log, webhook, etc.).
    """
    body: dict[str, Any] = await request.json()

    alerts = body.get("alerts", [])
    log.info(
        "Received %d alert(s) from Alertmanager (status=%s)",
        len(alerts),
        body.get("status", "unknown"),
    )

    from app.alerting.dispatcher import _fire_backends, _persist_alert
    from app.metrics.prometheus import alerts_fired_total

    for alert in alerts:
        labels = alert.get("labels", {})
        annotations = alert.get("annotations", {})
        severity_str = labels.get("severity", "info")
        status = alert.get("status", "firing")

        event = AlertEvent(
            alert_type=AlertType.SYSTEM,
            severity=_SEVERITY_MAP.get(severity_str, AlertSeverity.INFO),
            device_id=labels.get("device_id"),
            message=f"[Prometheus {status}] {labels.get('alertname', 'unknown')}: {annotations.get('summary', '')}",
            data={
                "alertname":   labels.get("alertname"),
                "status":      status,
                "description": annotations.get("description", ""),
                "labels":      labels,
                "startsAt":    alert.get("startsAt"),
                "endsAt":      alert.get("endsAt"),
            },
            created_at=datetime.now(timezone.utc),
        )

        await _persist_alert(event)
        await _fire_backends(event)

        alerts_fired_total.labels(
            alert_type=event.alert_type.value,
            severity=event.severity.value,
        ).inc()

    return Response(status_code=204)
