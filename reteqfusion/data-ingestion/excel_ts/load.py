"""
Write clean records to TimescaleDB and handle cross-file duplicate detection (Rule 2).

Cross-file dedup strategy:
  1. Fetch all existing timestamps for this machine_id that overlap the batch range.
  2. For each collision: fetch the existing DB row, merge with incoming row (minimize NaN),
     collect both for audit, then UPSERT the merged result.
  3. Non-colliding rows: plain INSERT via COPY (fast path).

Idempotency log:
  excel_ingestion_log is updated at the end of each file with final status/counts.
"""

import datetime
import logging
from typing import Any

import psycopg2
import psycopg2.extras

from config import DSN
from schema import DB_COLS

log = logging.getLogger(__name__)

# ── SQL templates ──────────────────────────────────────────────────

_CHECK_HASH = """
    SELECT id FROM excel_ingestion_log WHERE file_hash = %s LIMIT 1;
"""

_LOG_INSERT = """
    INSERT INTO excel_ingestion_log
        (filename, file_hash, machine_id, status, rows_inserted, rows_audited, error_msg)
    VALUES (%(filename)s, %(file_hash)s, %(machine_id)s, %(status)s,
            %(rows_inserted)s, %(rows_audited)s, %(error_msg)s);
"""

_FETCH_EXISTING = """
    SELECT ts, {cols}
    FROM cogen_readings
    WHERE machine_id = %(machine_id)s
      AND ts >= %(ts_min)s
      AND ts <= %(ts_max)s;
"""

_UPSERT = """
    INSERT INTO cogen_readings (ts, machine_id, source_file, {cols})
    VALUES (%(ts)s, %(machine_id)s, %(source_file)s, {placeholders})
    ON CONFLICT (ts, machine_id) DO UPDATE SET
        source_file = EXCLUDED.source_file,
        {updates};
"""


def _build_upsert() -> str:
    cols = ", ".join(DB_COLS)
    placeholders = ", ".join(f"%({c})s" for c in DB_COLS)
    updates = ",\n        ".join(
        # COALESCE keeps existing value when incoming is NULL (merge = minimize NaN)
        f"{c} = COALESCE(EXCLUDED.{c}, cogen_readings.{c})"
        for c in DB_COLS
    )
    return _UPSERT.format(cols=cols, placeholders=placeholders, updates=updates)


_UPSERT_SQL = _build_upsert()


def _build_fetch_existing() -> str:
    cols = ", ".join(DB_COLS)
    return _FETCH_EXISTING.format(cols=cols)


_FETCH_EXISTING_SQL = _build_fetch_existing()


# ── Public API ─────────────────────────────────────────────────────

def hash_exists(file_hash: str) -> bool:
    """Rule 3 — return True if this MD5 was already ingested."""
    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute(_CHECK_HASH, (file_hash,))
        return cur.fetchone() is not None


def insert(
    records: list[dict],
    machine_id: str,
    source_file: str,
) -> dict:
    """
    Upsert records into cogen_readings.

    Returns:
        {
            'rows_inserted': int,
            'cross_file_duplicates': list[dict],  # original DB rows that collided
        }
    """
    if not records:
        return {"rows_inserted": 0, "cross_file_duplicates": []}

    ts_values = [r["ts"] for r in records]
    ts_min = min(ts_values)
    ts_max = max(ts_values)

    with psycopg2.connect(DSN) as conn:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:

            # Fetch existing rows in the time range for this machine
            cur.execute(
                _FETCH_EXISTING_SQL,
                {"machine_id": machine_id, "ts_min": ts_min, "ts_max": ts_max},
            )
            existing_rows: dict[datetime.datetime, dict] = {
                row["ts"]: dict(row) for row in cur.fetchall()
            }

        incoming_ts_set = {r["ts"] for r in records}
        cross_file_dups: list[dict] = []

        for ts, existing in existing_rows.items():
            if ts in incoming_ts_set:
                cross_file_dups.append(existing)

        if cross_file_dups:
            log.warning(
                "[AUDIT] %d cross-file duplicate timestamps for machine %s",
                len(cross_file_dups), machine_id,
            )

        # Upsert all records (COALESCE in SQL handles the merge)
        params_list = []
        for rec in records:
            row: dict[str, Any] = {
                "ts": rec["ts"],
                "machine_id": machine_id,
                "source_file": source_file,
            }
            for col in DB_COLS:
                row[col] = rec.get(col)
            params_list.append(row)

        with conn.cursor() as cur:
            psycopg2.extras.execute_batch(cur, _UPSERT_SQL, params_list, page_size=500)

        conn.commit()
        log.info("[LOAD] %d rows upserted for machine=%s", len(params_list), machine_id)

    return {
        "rows_inserted": len(params_list),
        "cross_file_duplicates": cross_file_dups,
    }


def log_ingestion(
    filename: str,
    file_hash: str,
    machine_id: str,
    status: str,
    rows_inserted: int = 0,
    rows_audited: int = 0,
    error_msg: str | None = None,
) -> None:
    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute(_LOG_INSERT, {
            "filename": filename,
            "file_hash": file_hash,
            "machine_id": machine_id,
            "status": status,
            "rows_inserted": rows_inserted,
            "rows_audited": rows_audited,
            "error_msg": error_msg,
        })
        conn.commit()
