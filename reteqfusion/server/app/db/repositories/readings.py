from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.reading import SensorReading


# ── Insert ────────────────────────────────────────────────────

async def insert_processed_reading(db: AsyncSession, r: SensorReading) -> None:
    await db.execute(
        text("""
            INSERT INTO processed_readings (
                device_id, ts, received_at,
                temperature_c, humidity_pct,
                gas_raw_adc, gas_voltage_v, gas_rs_ohms, gas_pct, gas_alarm,
                voc_index,
                rssi_dbm, seq_id, buffered, anomaly_flag,
                latency_ms, validation_errors, ai_anomaly_score
            ) VALUES (
                :device_id, :ts, :received_at,
                :temperature_c, :humidity_pct,
                :gas_raw_adc, :gas_voltage_v, :gas_rs_ohms, :gas_pct, :gas_alarm,
                :voc_index,
                :rssi_dbm, :seq_id, :buffered, :anomaly_flag,
                :latency_ms, :validation_errors, :ai_anomaly_score
            )
        """),
        {
            "device_id":        r.device_id,
            "ts":               r.timestamp,
            "received_at":      r.received_at,
            "temperature_c":    r.temperature_c,
            "humidity_pct":     r.humidity_pct,
            "gas_raw_adc":      r.gas_raw_adc,
            "gas_voltage_v":    r.gas_voltage_v,
            "gas_rs_ohms":      r.gas_rs_ohms,
            "gas_pct":          r.gas_pct,
            "gas_alarm":        r.gas_alarm,
            "voc_index":        r.voc_index,
            "rssi_dbm":         r.rssi_dbm,
            "seq_id":           r.seq_id,
            "buffered":         r.buffered,
            "anomaly_flag":     r.anomaly_flag,
            "latency_ms":       r.latency_ms,
            "validation_errors": r.validation_errors,
            "ai_anomaly_score": r.ai_anomaly_score,
        },
    )
    await db.commit()


# ── Queries ───────────────────────────────────────────────────

async def get_latest_per_device(db: AsyncSession) -> list[dict]:
    """Latest processed reading for each known device."""
    result = await db.execute(
        text("""
            SELECT DISTINCT ON (device_id)
                device_id, ts, received_at,
                temperature_c, humidity_pct,
                gas_raw_adc, gas_voltage_v, gas_rs_ohms, gas_pct, gas_alarm,
                voc_index,
                rssi_dbm, seq_id, buffered, anomaly_flag,
                latency_ms, validation_errors, ai_anomaly_score
            FROM processed_readings
            ORDER BY device_id, ts DESC
        """)
    )
    return [dict(row._mapping) for row in result]


async def get_readings(
    db: AsyncSession,
    device_id: Optional[str] = None,
    from_ts: Optional[datetime] = None,
    to_ts: Optional[datetime] = None,
    fields: Optional[list[str]] = None,
    anomaly_only: bool = False,
    buffered_only: bool = False,
    limit: int = 1000,
    offset: int = 0,
    order: str = "desc",
) -> list[dict]:
    """
    Flexible time-range query with per-field filtering.
    Supports field projection for lightweight API consumers (Part 2 pipeline).
    """
    allowed_fields = {
        "device_id", "ts", "received_at",
        "temperature_c", "humidity_pct",
        "gas_raw_adc", "gas_voltage_v", "gas_rs_ohms", "gas_pct", "gas_alarm",
        "voc_index",
        "rssi_dbm", "seq_id", "buffered", "anomaly_flag",
        "latency_ms", "validation_errors", "ai_anomaly_score",
    }

    if fields:
        # Always include identity columns
        select_cols = ", ".join(
            f for f in ["device_id", "ts", "seq_id"] + fields
            if f in allowed_fields
        )
    else:
        select_cols = "*"

    where_clauses: list[str] = []
    params: dict[str, Any] = {"limit": limit, "offset": offset}

    if device_id:
        where_clauses.append("device_id = :device_id")
        params["device_id"] = device_id

    if from_ts:
        where_clauses.append("ts >= :from_ts")
        params["from_ts"] = from_ts

    if to_ts:
        where_clauses.append("ts <= :to_ts")
        params["to_ts"] = to_ts

    if anomaly_only:
        where_clauses.append("anomaly_flag = TRUE")

    if buffered_only:
        where_clauses.append("buffered = TRUE")

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    order_dir = "ASC" if order.lower() == "asc" else "DESC"

    result = await db.execute(
        text(f"""
            SELECT {select_cols}
            FROM processed_readings
            {where_sql}
            ORDER BY ts {order_dir}
            LIMIT :limit OFFSET :offset
        """),
        params,
    )
    return [dict(row._mapping) for row in result]


async def count_readings(
    db: AsyncSession,
    device_id: Optional[str] = None,
    from_ts: Optional[datetime] = None,
    to_ts: Optional[datetime] = None,
) -> int:
    params: dict[str, Any] = {}
    where_clauses: list[str] = []

    if device_id:
        where_clauses.append("device_id = :device_id")
        params["device_id"] = device_id
    if from_ts:
        where_clauses.append("ts >= :from_ts")
        params["from_ts"] = from_ts
    if to_ts:
        where_clauses.append("ts <= :to_ts")
        params["to_ts"] = to_ts

    where_sql = ("WHERE " + " AND ".join(where_clauses)) if where_clauses else ""
    result = await db.execute(
        text(f"SELECT COUNT(*) FROM processed_readings {where_sql}"), params
    )
    return result.scalar_one()
