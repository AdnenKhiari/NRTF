from __future__ import annotations

from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db
from app.db.repositories.readings import get_readings, get_latest_per_device, count_readings

router = APIRouter(prefix="/readings", tags=["Readings"])


@router.get("/latest", summary="Latest reading per device")
async def latest(db: AsyncSession = Depends(get_db)) -> list[dict]:
    """Returns the most recent processed reading for each known device."""
    return await get_latest_per_device(db)


@router.get("", summary="Time-range query with filtering")
async def readings(
    device_id:    Optional[str]      = Query(None,  description="Filter by device ID"),
    from_ts:      Optional[datetime] = Query(None,  description="Start of time range (ISO 8601)"),
    to_ts:        Optional[datetime] = Query(None,  description="End of time range (ISO 8601)"),
    fields:       Optional[str]      = Query(None,  description="Comma-separated field names for projection"),
    anomaly_only: bool               = Query(False, description="Return only anomaly-flagged readings"),
    buffered_only: bool              = Query(False, description="Return only buffered (replayed) readings"),
    limit:        int                = Query(1000,  ge=1, le=10000),
    offset:       int                = Query(0,     ge=0),
    order:        str                = Query("desc", regex="^(asc|desc)$"),
    db: AsyncSession = Depends(get_db),
) -> dict:
    """
    Flexible time-range query.
    Used by Part 2 pipeline to fetch IoT data for any time window.

    Field projection example: `?fields=temperature_c,humidity_pct,gas_pct,voc_index`
    """
    field_list = [f.strip() for f in fields.split(",")] if fields else None

    rows = await get_readings(
        db,
        device_id=device_id,
        from_ts=from_ts,
        to_ts=to_ts,
        fields=field_list,
        anomaly_only=anomaly_only,
        buffered_only=buffered_only,
        limit=limit,
        offset=offset,
        order=order,
    )

    total = await count_readings(db, device_id=device_id, from_ts=from_ts, to_ts=to_ts)

    return {
        "total":    total,
        "limit":    limit,
        "offset":   offset,
        "count":    len(rows),
        "readings": rows,
    }
