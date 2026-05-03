"""
Read one .xlsx report file and return structured records.

Layout (0-indexed rows):
  row 9  → date values  — openpyxl delivers these as datetime.datetime
  row 10 → time values  — openpyxl delivers these as datetime.time
  rows 11-62 → 52 measurement parameters (see schema.PARAM_MAP)
  data columns start at index 4 (columns 0-3 are labels/headers)

Returns
-------
dict with keys:
  md5            : str   — hex digest of raw file bytes
  records        : list[dict]  — columns with valid timestamps
  missing_ts_cols: list[dict]  — columns where timestamp could not be parsed (Rule 1)

Each record / missing_ts_col dict has:
  ts (datetime | missing)  + all 52 DB column names (float | None)
  For missing_ts_cols: 'col_index' (int) replaces 'ts'.
"""

import datetime
import hashlib
import logging
from pathlib import Path

import pandas as pd

from schema import DATA_COL_START, DB_COLS, PARAM_MAP

log = logging.getLogger(__name__)


def file_md5(path: Path) -> str:
    return hashlib.md5(path.read_bytes()).hexdigest()


def _parse_ts(date_val, time_val) -> datetime.datetime | None:
    """Combine a date and time cell into a tz-naive datetime. Returns None on any failure."""
    try:
        if pd.isna(date_val) or pd.isna(time_val):
            return None
    except (TypeError, ValueError):
        pass

    try:
        # ── Resolve the date part ──────────────────────────────
        if isinstance(date_val, datetime.datetime):
            d = date_val.date()
        elif isinstance(date_val, datetime.date):
            d = date_val
        elif isinstance(date_val, str):
            s = date_val.strip()
            # Try DD/MM/YYYY first (most common in these reports), then ISO
            for fmt in ("%d/%m/%Y", "%Y-%m-%d", "%d-%m-%Y", "%m/%d/%Y"):
                try:
                    d = datetime.datetime.strptime(s, fmt).date()
                    break
                except ValueError:
                    continue
            else:
                return None
        else:
            return None

        # ── Resolve the time part ──────────────────────────────
        if isinstance(time_val, datetime.time):
            t = time_val
        elif isinstance(time_val, str):
            s = time_val.strip()
            for fmt in ("%H:%M:%S", "%H:%M"):
                try:
                    t = datetime.datetime.strptime(s, fmt).time()
                    break
                except ValueError:
                    continue
            else:
                return None
        elif isinstance(time_val, (int, float)):
            # Excel sometimes stores time as a fractional day float
            total_secs = round(time_val * 86400)
            t = (datetime.datetime.min + datetime.timedelta(seconds=total_secs)).time()
        else:
            return None

        return datetime.datetime.combine(d, t)
    except Exception:
        return None


def _coerce_float(val) -> float | None:
    """Coerce a cell value to float; return None for NaN / non-numeric."""
    try:
        if pd.isna(val):
            return None
    except (TypeError, ValueError):
        pass
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def extract(path: Path) -> dict:
    md5 = file_md5(path)
    stem = path.stem

    df = pd.read_excel(path, header=None, engine="openpyxl")

    date_row = df.iloc[9]
    time_row = df.iloc[10]
    n_cols = df.shape[1]
    n_rows = df.shape[0]

    records: list[dict] = []
    missing_ts_cols: list[dict] = []

    for col_idx in range(DATA_COL_START, n_cols):
        ts = _parse_ts(date_row.iloc[col_idx], time_row.iloc[col_idx])

        row_data: dict = {}
        for (row_idx, col_name, _) in PARAM_MAP:
            if row_idx < n_rows:
                row_data[col_name] = _coerce_float(df.iloc[row_idx, col_idx])
            else:
                row_data[col_name] = None

        if ts is None:
            missing_ts_cols.append({"col_index": col_idx, **row_data})
        else:
            records.append({"ts": ts, **row_data})

    log.info(
        "[EXTRACT] %s — %d valid columns, %d missing-timestamp columns",
        stem, len(records), len(missing_ts_cols),
    )

    return {
        "md5": md5,
        "records": records,
        "missing_ts_cols": missing_ts_cols,
    }
