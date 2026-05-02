"""
Server-Sent Events endpoint — real-time live feed of processed readings.

Pattern: broadcast queue per subscriber.
The pipeline orchestrator calls broadcaster.publish() after each message.
Each SSE client drains its own queue.
"""
from __future__ import annotations

import asyncio
import json
import logging
from datetime import datetime

from fastapi import APIRouter, Request
from sse_starlette.sse import EventSourceResponse

from app.config import settings

log = logging.getLogger(__name__)

router = APIRouter(prefix="/stream", tags=["Stream"])


class SSEBroadcaster:
    def __init__(self) -> None:
        self._queues: set[asyncio.Queue] = set()

    async def publish(self, data: dict) -> None:
        """Push data to all active SSE subscribers."""
        dead: list[asyncio.Queue] = []
        for q in self._queues:
            try:
                q.put_nowait(data)
            except asyncio.QueueFull:
                dead.append(q)

        for q in dead:
            self._queues.discard(q)

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=settings.SSE_QUEUE_MAX_SIZE)
        self._queues.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._queues.discard(q)

    @property
    def subscriber_count(self) -> int:
        return len(self._queues)


broadcaster = SSEBroadcaster()


def _default_serializer(obj):
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Not serializable: {type(obj)}")


@router.get("", summary="Live SSE feed of processed readings")
async def stream(request: Request):
    """
    Server-Sent Events stream.
    Each event is a JSON-encoded processed SensorReading.
    Clients receive data as it arrives from devices — no polling needed.

    Usage:
        curl -N http://localhost:8000/api/v1/stream
        const es = new EventSource('/api/v1/stream');
    """
    queue = broadcaster.subscribe()

    async def event_generator():
        try:
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.wait_for(
                        queue.get(),
                        timeout=settings.SSE_HEARTBEAT_INTERVAL,
                    )
                    yield {
                        "event": "reading",
                        "data":  json.dumps(data, default=_default_serializer),
                    }
                except asyncio.TimeoutError:
                    # Heartbeat — keeps the connection alive through proxies
                    yield {"event": "heartbeat", "data": "{}"}
        finally:
            broadcaster.unsubscribe(queue)
            log.debug("SSE client disconnected")

    return EventSourceResponse(event_generator())
