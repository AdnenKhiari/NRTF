from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_db
from app.db.repositories.devices import get_all_devices, get_device, get_device_uptime_pct

router = APIRouter(prefix="/devices", tags=["Devices"])


@router.get("", summary="List all known devices")
async def list_devices(db: AsyncSession = Depends(get_db)) -> list[dict]:
    return await get_all_devices(db)


@router.get("/{device_id}", summary="Device details + uptime")
async def device_detail(device_id: str, db: AsyncSession = Depends(get_db)) -> dict:
    device = await get_device(db, device_id)
    if not device:
        raise HTTPException(status_code=404, detail=f"Device {device_id!r} not found")

    uptime_pct = await get_device_uptime_pct(db, device_id)
    return {**device, "uptime_pct": uptime_pct}
