"""
Structured log alert backend — always active.
Logs every alert as structured JSON. Compatible with Loki, ELK, CloudWatch, etc.
"""
from __future__ import annotations

import logging

from app.alerting.backends.base import AlertBackend
from app.models.alert import AlertEvent

log = logging.getLogger("reteq.alerts")


class StructuredLogBackend(AlertBackend):
    async def send(self, event: AlertEvent) -> None:
        log.warning(
            event.message,
            extra={
                "alert_type": event.alert_type.value,
                "severity":   event.severity.value,
                "device_id":  event.device_id,
                "data":       event.data,
                "created_at": event.created_at.isoformat(),
            },
        )
