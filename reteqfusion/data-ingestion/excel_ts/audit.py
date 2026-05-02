"""
Write audit CSV files for Rules 1 and 2.

Directories (relative to this file):
  audit/missing_timestamps/    ← Rule 1
  audit/duplicate_timestamps/  ← Rule 2
"""

import csv
import logging
from datetime import datetime
from pathlib import Path

from config import AUDIT_DIR
from schema import DB_COLS

log = logging.getLogger(__name__)

_MISSING_DIR = AUDIT_DIR / "missing_timestamps"
_DUPLICATE_DIR = AUDIT_DIR / "duplicate_timestamps"

# Column headers shared by both audit files
_MISSING_COLS = ["col_index", "audit_reason"] + DB_COLS
_DUP_COLS = ["ts", "audit_reason"] + DB_COLS


def _ensure_dirs() -> None:
    _MISSING_DIR.mkdir(parents=True, exist_ok=True)
    _DUPLICATE_DIR.mkdir(parents=True, exist_ok=True)


def write_missing(entries: list[dict], stem: str) -> Path | None:
    """Rule 1 — write columns whose timestamp could not be parsed."""
    if not entries:
        return None

    _ensure_dirs()
    now = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = _MISSING_DIR / f"{stem}_{now}.csv"

    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_MISSING_COLS, extrasaction="ignore")
        writer.writeheader()
        for entry in entries:
            writer.writerow({**entry, "audit_reason": "missing_timestamp"})

    log.info("[AUDIT] Rule 1 — %d missing-timestamp columns → %s", len(entries), out)
    return out


def write_duplicates(rows: list[dict], stem: str) -> Path | None:
    """Rule 2 — write all original rows that shared a timestamp (including the kept one)."""
    if not rows:
        return None

    _ensure_dirs()
    now = datetime.now().strftime("%Y%m%d_%H%M%S")
    out = _DUPLICATE_DIR / f"{stem}_{now}.csv"

    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=_DUP_COLS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({**row, "audit_reason": "duplicate_timestamp"})

    log.info("[AUDIT] Rule 2 — %d duplicate rows → %s", len(rows), out)
    return out
