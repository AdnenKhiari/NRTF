from __future__ import annotations

from datetime import datetime
from typing import Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def upsert_device(
    db: AsyncSession,
    device_id: str,
    last_seen: datetime,
    last_seq_id: Optional[int] = None,
    is_online: bool = True,
) -> None:
    await db.execute(
        text("""
            INSERT INTO devices (device_id, first_seen, last_seen, last_seq_id, is_online, message_count)
            VALUES (:device_id, :last_seen, :last_seen, :last_seq_id, :is_online, 1)
            ON CONFLICT (device_id) DO UPDATE SET
                last_seen    = EXCLUDED.last_seen,
                last_seq_id  = COALESCE(EXCLUDED.last_seq_id, devices.last_seq_id),
                is_online    = EXCLUDED.is_online,
                message_count = devices.message_count + 1
        """),
        {
            "device_id":   device_id,
            "last_seen":   last_seen,
            "last_seq_id": last_seq_id,
            "is_online":   is_online,
        },
    )
    await db.commit()


async def increment_gap_count(db: AsyncSession, device_id: str) -> None:
    await db.execute(
        text("""
            UPDATE devices SET gap_count = gap_count + 1
            WHERE device_id = :device_id
        """),
        {"device_id": device_id},
    )
    await db.commit()


async def set_device_offline(db: AsyncSession, device_id: str) -> None:
    await db.execute(
        text("UPDATE devices SET is_online = FALSE WHERE device_id = :device_id"),
        {"device_id": device_id},
    )
    await db.commit()


async def get_all_devices(db: AsyncSession) -> list[dict]:
    result = await db.execute(
        text("""
            SELECT device_id, first_seen, last_seen, last_seq_id,
                   gap_count, message_count, is_online, metadata
            FROM devices ORDER BY last_seen DESC NULLS LAST
        """)
    )
    return [dict(row._mapping) for row in result]


async def get_device(db: AsyncSession, device_id: str) -> Optional[dict]:
    result = await db.execute(
        text("""
            SELECT device_id, first_seen, last_seen, last_seq_id,
                   gap_count, message_count, is_online, metadata
            FROM devices WHERE device_id = :device_id
        """),
        {"device_id": device_id},
    )
    row = result.one_or_none()
    return dict(row._mapping) if row else None


async def get_device_uptime_pct(
    db: AsyncSession,
    device_id: str,
    from_ts: Optional[datetime] = None,
) -> Optional[float]:
    params: dict = {"device_id": device_id}
    extra = ""
    if from_ts:
        extra = "AND window_start >= :from_ts"
        params["from_ts"] = from_ts

    result = await db.execute(
        text(f"""
            SELECT
                COUNT(*) FILTER (WHERE had_data) * 100.0 / NULLIF(COUNT(*), 0) AS uptime_pct
            FROM uptime_windows
            WHERE device_id = :device_id {extra}
        """),
        params,
    )
    row = result.one_or_none()
    return float(row[0]) if row and row[0] is not None else None


async def record_uptime_window(
    db: AsyncSession,
    device_id: str,
    window_start: datetime,
    window_end: datetime,
    had_data: bool,
    msg_count: int,
) -> None:
    await db.execute(
        text("""
            INSERT INTO uptime_windows (device_id, window_start, window_end, had_data, msg_count)
            VALUES (:device_id, :window_start, :window_end, :had_data, :msg_count)
        """),
        {
            "device_id":    device_id,
            "window_start": window_start,
            "window_end":   window_end,
            "had_data":     had_data,
            "msg_count":    msg_count,
        },
    )
    await db.commit()
