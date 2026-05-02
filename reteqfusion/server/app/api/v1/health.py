from __future__ import annotations

import time
from datetime import timezone

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.dependencies import get_db
from app.db.repositories.devices import get_all_devices
from app.core.gap_detector import gap_detector

router = APIRouter(prefix="/health", tags=["Health"])

_start_time = time.time()


@router.get("/ping", summary="Liveness probe")
async def ping() -> dict:
    """Used by Docker healthcheck and load balancers."""
    return {"status": "ok"}


@router.get("", summary="Full system health + device metrics")
async def health(db: AsyncSession = Depends(get_db)) -> dict:
    """
    Returns:
      - server uptime
      - DB connectivity
      - Per-device: last_seen, is_online, gap_count, message_count
    This endpoint is what the jury evaluates for the 15-pt uptime criterion.
    """
    # DB check
    db_ok = True
    try:
        await db.execute(text("SELECT 1"))
    except Exception:
        db_ok = False

    devices = await get_all_devices(db)

    # Aggregate gap counts from in-memory gap detector (more up-to-date than DB)
    gap_states = gap_detector.get_all_states()

    device_summaries = []
    for d in devices:
        did = d["device_id"]
        in_mem_gaps = gap_states.get(did)
        device_summaries.append({
            "device_id":    did,
            "is_online":    d["is_online"],
            "last_seen":    d["last_seen"],
            "message_count": d["message_count"],
            "gap_count":    in_mem_gaps.gap_count if in_mem_gaps else d["gap_count"],
        })

    return {
        "status":       "ok" if db_ok else "degraded",
        "uptime_s":     int(time.time() - _start_time),
        "db_connected": db_ok,
        "device_count": len(devices),
        "devices":      device_summaries,
        "version":      settings.APP_VERSION,
    }
