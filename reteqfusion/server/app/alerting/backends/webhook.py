"""
HTTP Webhook alert backend.
Posts AlertEvent JSON to any external URL — Slack, PagerDuty, Grafana, custom endpoint.
Configured via ALERT_WEBHOOK_URL env var.
"""
from __future__ import annotations

import logging

import httpx

from app.alerting.backends.base import AlertBackend
from app.config import settings
from app.models.alert import AlertEvent

log = logging.getLogger(__name__)


class WebhookBackend(AlertBackend):
    def __init__(self, url: str) -> None:
        self._url = url
        self._client = httpx.AsyncClient(timeout=settings.ALERT_WEBHOOK_TIMEOUT)

    async def send(self, event: AlertEvent) -> None:
        payload = event.model_dump(mode="json")
        try:
            r = await self._client.post(self._url, json=payload)
            if r.status_code >= 400:
                log.warning(
                    "Webhook returned error",
                    extra={"status": r.status_code, "url": self._url},
                )
        except httpx.RequestError as exc:
            log.error(
                "Webhook delivery failed",
                extra={"url": self._url, "error": str(exc)},
            )
