"""
MQTT message dispatcher.
Routes messages by topic pattern to the appropriate handler.
"""
from __future__ import annotations

import json
import logging

log = logging.getLogger(__name__)

# Topic patterns
_DATA_INFIX   = "/data"
_STATUS_INFIX = "/status"


async def dispatch_message(topic: str, payload: bytes) -> None:
    """Route an MQTT message to the correct handler based on topic suffix."""

    if topic.endswith(_DATA_INFIX):
        await _handle_data(topic, payload)
    elif topic.endswith(_STATUS_INFIX):
        await _handle_status(topic, payload)
    else:
        log.debug("Unhandled topic", extra={"topic": topic})


async def _handle_data(topic: str, payload: bytes) -> None:
    """
    Flow 2 — real-time processing pipeline.
    Decode JSON and run through the full pipeline.
    """
    from app.pipeline.orchestrator import pipeline

    try:
        data = json.loads(payload.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        log.error("Bad JSON on data topic", extra={"topic": topic, "error": str(exc)})
        return

    await pipeline.run(data)


async def _handle_status(topic: str, payload: bytes) -> None:
    """
    Handle device heartbeat / status messages.
    Updates device online state and broadcasts to SSE stream.
    """
    from app.db.engine import AsyncSessionFactory
    from app.db.repositories.devices import upsert_device
    from app.models.device import DeviceStatus
    from datetime import datetime, timezone

    try:
        data = json.loads(payload.decode("utf-8"))
        status = DeviceStatus.model_validate(data)
    except Exception as exc:
        log.warning("Bad device status payload", extra={"topic": topic, "error": str(exc)})
        return

    async with AsyncSessionFactory() as db:
        await upsert_device(
            db,
            device_id=status.device_id,
            last_seen=datetime.now(timezone.utc),
            is_online=status.online,
        )

    log.debug("Device status updated", extra={
        "device_id": status.device_id,
        "online":    status.online,
    })
