"""
Apply Rule 2 — duplicate timestamp deduplication (within-file).

Cross-file duplicates are handled in load.py after querying the DB.

Returns
-------
dict:
  clean      : list[dict]  — one merged row per unique timestamp, ready for insert
  duplicates : list[dict]  — ALL original rows that had a duplicate ts (for audit)
"""

import logging
from collections import defaultdict

from schema import DB_COLS

log = logging.getLogger(__name__)


def _merge_rows(rows: list[dict]) -> dict:
    """
    Merge duplicate-ts rows by taking the first non-None value for each column.
    This minimises NaN: if two rows cover the same timestamp, they complement each other.
    """
    merged: dict = {"ts": rows[0]["ts"]}
    for col in DB_COLS:
        for row in rows:
            v = row.get(col)
            if v is not None:
                merged[col] = v
                break
        else:
            merged[col] = None
    return merged


def transform(records: list[dict], filename: str) -> dict:
    by_ts: dict = defaultdict(list)
    for rec in records:
        by_ts[rec["ts"]].append(rec)

    clean: list[dict] = []
    duplicates: list[dict] = []

    for ts, rows in by_ts.items():
        if len(rows) > 1:
            log.warning(
                "[AUDIT] %d duplicate timestamps in %s at %s",
                len(rows), filename, ts,
            )
            duplicates.extend(rows)
            clean.append(_merge_rows(rows))
        else:
            clean.append(rows[0])

    return {"clean": clean, "duplicates": duplicates}
