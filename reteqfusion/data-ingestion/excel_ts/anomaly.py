"""
Anomaly detection for cogen_readings.

Two complementary methods run in sequence and their union is stored:

  1. Statistical (Z-score + IQR)
     Per-column, per rolling window.
     Flags a row if ANY feature has |z| > Z_THRESH OR falls outside
     [Q1 - k*IQR, Q3 + k*IQR] within the local window.

  2. Isolation Forest (rolling window)
     Multi-variate anomaly detector.
     Trained on a sliding window of WINDOW_SIZE rows, scored on every row.
     Anomaly = score < IF_THRESHOLD (i.e. isolation score < 0.5 = contamination > 50%).

Results are upserted into cogen_anomaly_scores:
  - One row per (ts, machine_id)
  - stat_anomaly bool, if_anomaly bool, combined_anomaly bool
  - z_score_max: worst |z| across features
  - if_score: raw Isolation Forest anomaly score (-1..+1, lower = more anomalous)
  - flagged_features: text[] of columns that triggered the stat flag

Usage
-----
    python anomaly.py --machine-id kilani-cogen
    python anomaly.py --machine-id kilani-cogen --start 2025-06-01 --end 2025-09-01
    python anomaly.py --machine-id kilani-cogen --window-size 2000 --contamination 0.05
"""

import argparse
import logging
import sys
from typing import Optional

import numpy as np
import pandas as pd
import psycopg2
import psycopg2.extras
from sklearn.ensemble import IsolationForest
from sklearn.preprocessing import RobustScaler

from config import DSN

log = logging.getLogger(__name__)

# ── Instantaneous features only (no cumulative counters) ──────────────────────
# Cumulative counters (kWh/Nm³ meters) would trivially be "anomalous" when
# the counter rolls over or is reset, so we exclude them.
FEATURES = [
    "puissance_nette_kw",
    "puissance_brute_kw",
    "gaz_debit_nm3h",
    "vitesse_rpm",
    "facteur_puissance",
    "voltage_v",
    "courant_p1_a",
    "courant_p2_a",
    "courant_p3_a",
    "rendement_electrique_pct",
    "rendement_thermique_pct",
    "rendement_total_pct",
    "eau_glacee_temp_entree_c",
    "eau_glacee_temp_sortie_c",
    "eau_glacee_debit_m3h",
    "eau_glacee_puissance_kw",
    "eau_chaude_rec_temp_entree_c",
    "eau_chaude_rec_temp_sortie_c",
    "eau_chaude_rec_debit_m3h",
    "eau_chaude_rec_puissance_kw",
    "alpha_san_temp_entree_c",
    "alpha_san_temp_sortie_c",
    "alpha_san_debit_m3h",
    "alpha_san_puissance_kw",
    "alpha_temp_entree_c",
    "alpha_temp_sortie_c",
    "alpha_debit_m3h",
    "alpha_puissance_kw",
    "gamma_temp_entree_c",
    "gamma_temp_sortie_c",
    "gamma_debit_m3h",
    "gamma_puissance_kw",
]

# ── Defaults ──────────────────────────────────────────────────────────────────
DEFAULT_WINDOW   = 2000    # ~2 weeks at 10-min intervals
DEFAULT_CONTAM   = 0.04    # 4% expected contamination for Isolation Forest
Z_THRESH         = 3.5     # |z-score| threshold
IQR_K            = 2.5     # IQR multiplier for fence
MIN_NON_NAN      = 10      # min non-null values in a window to compute stats
IF_SCORE_THRESH  = 0.0     # IF raw score < 0 → anomaly (sklearn convention: -1=anomaly)


# ── DB schema ─────────────────────────────────────────────────────────────────

_DDL = """
CREATE TABLE IF NOT EXISTS cogen_anomaly_scores (
    ts                  TIMESTAMPTZ  NOT NULL,
    machine_id          TEXT         NOT NULL,
    stat_anomaly        BOOLEAN      NOT NULL DEFAULT FALSE,
    if_anomaly          BOOLEAN      NOT NULL DEFAULT FALSE,
    combined_anomaly    BOOLEAN      NOT NULL DEFAULT FALSE,
    z_score_max         DOUBLE PRECISION,
    if_score            DOUBLE PRECISION,
    flagged_features    TEXT[]       DEFAULT '{}',
    null_feature_count  INTEGER      DEFAULT 0,
    computed_at         TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    PRIMARY KEY (ts, machine_id)
);

CREATE INDEX IF NOT EXISTS cogen_anomaly_ts_machine
    ON cogen_anomaly_scores (machine_id, ts DESC);

CREATE INDEX IF NOT EXISTS cogen_anomaly_combined
    ON cogen_anomaly_scores (machine_id, combined_anomaly, ts DESC)
    WHERE combined_anomaly = TRUE;
"""

_UPSERT = """
INSERT INTO cogen_anomaly_scores
    (ts, machine_id, stat_anomaly, if_anomaly, combined_anomaly,
     z_score_max, if_score, flagged_features, null_feature_count, computed_at)
VALUES
    (%(ts)s, %(machine_id)s, %(stat_anomaly)s, %(if_anomaly)s, %(combined_anomaly)s,
     %(z_score_max)s, %(if_score)s, %(flagged_features)s, %(null_feature_count)s, NOW())
ON CONFLICT (ts, machine_id) DO UPDATE SET
    stat_anomaly      = EXCLUDED.stat_anomaly,
    if_anomaly        = EXCLUDED.if_anomaly,
    combined_anomaly  = EXCLUDED.combined_anomaly,
    z_score_max       = EXCLUDED.z_score_max,
    if_score          = EXCLUDED.if_score,
    flagged_features  = EXCLUDED.flagged_features,
    null_feature_count= EXCLUDED.null_feature_count,
    computed_at       = NOW();
"""


def ensure_table() -> None:
    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        cur.execute(_DDL)
        conn.commit()
    log.info("[DB] cogen_anomaly_scores table ready")


# ── Data loading ──────────────────────────────────────────────────────────────

def load_data(machine_id: str, start: Optional[str], end: Optional[str]) -> pd.DataFrame:
    cols = ", ".join(FEATURES)
    where = ["machine_id = %(mid)s"]
    params: dict = {"mid": machine_id}
    if start:
        where.append("ts >= %(start)s")
        params["start"] = start
    if end:
        where.append("ts <= %(end)s")
        params["end"] = end

    sql = f"""
        SELECT ts, {cols}
        FROM cogen_readings
        WHERE {' AND '.join(where)}
        ORDER BY ts
    """
    with psycopg2.connect(DSN) as conn:
        df = pd.read_sql(sql, conn, params=params, parse_dates=["ts"])

    df = df.set_index("ts").sort_index()
    log.info("[LOAD] %d rows, %d features, range %s → %s",
             len(df), len(FEATURES), df.index.min(), df.index.max())
    return df


# ── Method 1: Statistical (rolling Z-score + IQR fence) ──────────────────────

def stat_detect(df: pd.DataFrame, window: int) -> pd.DataFrame:
    """
    For each column, compute rolling z-score and rolling IQR fence.
    A row is flagged if ANY column exceeds either threshold.

    Returns a DataFrame with columns:
        stat_anomaly (bool), z_score_max (float), flagged_features (list[str])
    """
    log.info("[STAT] Running rolling Z-score + IQR over window=%d ...", window)

    n = len(df)
    stat_anomaly     = np.zeros(n, dtype=bool)
    z_score_max      = np.zeros(n, dtype=float)
    flagged_features: list[list[str]] = [[] for _ in range(n)]

    for col in FEATURES:
        series = pd.to_numeric(df[col], errors="coerce")
        non_null = series.notna().values

        # Rolling stats
        roll_mean = series.rolling(window, min_periods=MIN_NON_NAN, center=False).mean().values
        roll_std  = series.rolling(window, min_periods=MIN_NON_NAN, center=False).std().values
        roll_q1   = series.rolling(window, min_periods=MIN_NON_NAN, center=False).quantile(0.25).values
        roll_q3   = series.rolling(window, min_periods=MIN_NON_NAN, center=False).quantile(0.75).values
        sv        = series.values.astype(float)

        # Z-score flag
        with np.errstate(invalid="ignore", divide="ignore"):
            z = np.where(roll_std > 0, np.abs((sv - roll_mean) / roll_std), 0.0)
        z_flag = non_null & np.isfinite(z) & (z > Z_THRESH)

        # IQR fence flag
        iqr   = roll_q3 - roll_q1
        lower = roll_q1 - IQR_K * iqr
        upper = roll_q3 + IQR_K * iqr
        iqr_flag = non_null & np.isfinite(lower) & np.isfinite(upper) & \
                   ((sv < lower) | (sv > upper))

        col_flag = z_flag | iqr_flag

        # Update max z-score and flagged feature lists
        np.maximum(z_score_max, np.where(col_flag, np.where(np.isfinite(z), z, Z_THRESH + 1), 0.0),
                   out=z_score_max)

        for i in np.where(col_flag)[0]:
            flagged_features[i].append(col)

        stat_anomaly |= col_flag

    result = pd.DataFrame({
        "stat_anomaly":     stat_anomaly,
        "z_score_max":      z_score_max,
        "flagged_features": flagged_features,
    }, index=df.index)

    n_anom = stat_anomaly.sum()
    log.info("[STAT] Done — %d anomalies flagged (%.2f%%)", n_anom, 100 * n_anom / n)
    return result


# ── Method 2: Isolation Forest (rolling window) ───────────────────────────────

def if_detect(df: pd.DataFrame, window: int, contamination: float) -> pd.Series:
    """
    Slide a window of `window` rows across the data.
    Train an Isolation Forest on the window, score the centre point.
    Returns a Series of IF anomaly scores (float) and a bool Series.
    """
    log.info("[IF] Running Isolation Forest (window=%d, contamination=%.3f) ...", window, contamination)

    # Fill NaN with column median for model input (nulls ≠ anomaly per se).
    # Columns with all-NaN will retain NaN after fill — replace those with 0.
    import warnings
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        col_medians = df[FEATURES].median()
    X = df[FEATURES].fillna(col_medians).fillna(0.0).values
    n = len(X)

    scores     = np.full(n, np.nan)
    if_anomaly = np.zeros(n, dtype=bool)

    scaler = RobustScaler()
    half   = window // 2
    step   = max(1, window // 10)  # re-train every `step` rows (≈ 1.5 days)

    current_model   = None
    current_scaler  = None
    last_train_i    = -step  # force train on first iteration

    import warnings
    for i in range(n):
        # Re-train only every `step` rows
        if i - last_train_i >= step:
            win_start = max(0, i - half)
            win_end   = min(n, win_start + window)
            win_start = max(0, win_end - window)   # re-align from end

            X_win = X[win_start:win_end]
            if len(X_win) < 50:
                scores[i] = 0.0
                continue

            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                current_scaler = RobustScaler()
                X_win_scaled   = current_scaler.fit_transform(X_win)

            current_model = IsolationForest(
                n_estimators=100,
                contamination=contamination,
                random_state=42,
                n_jobs=-1,
            )
            current_model.fit(X_win_scaled)
            last_train_i = i

            pct = 100 * i / n
            log.info("[IF]  trained at row %d / %d (%.0f%%) — window [%d:%d]",
                     i, n, pct, win_start, win_end)

        if current_model is None:
            continue

        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            X_i_scaled = current_scaler.transform(X[[i]])

        # decision_function: negative = anomaly, positive = normal
        scores[i]     = float(current_model.decision_function(X_i_scaled)[0])
        if_anomaly[i] = scores[i] < IF_SCORE_THRESH

    result = pd.DataFrame({
        "if_score":   scores,
        "if_anomaly": if_anomaly,
    }, index=df.index)

    n_anom = if_anomaly.sum()
    log.info("[IF] Done — %d anomalies flagged (%.2f%%)", n_anom, 100 * n_anom / n)
    return result


# ── Save to DB ────────────────────────────────────────────────────────────────

def save_results(df: pd.DataFrame, stat: pd.DataFrame, isoforest: pd.DataFrame,
                 machine_id: str) -> None:
    null_counts = df[FEATURES].isna().sum(axis=1)

    records = []
    for ts in df.index:
        s = stat.loc[ts]
        f = isoforest.loc[ts]
        combined = bool(s["stat_anomaly"]) or bool(f["if_anomaly"])
        records.append({
            "ts":               ts,
            "machine_id":       machine_id,
            "stat_anomaly":     bool(s["stat_anomaly"]),
            "if_anomaly":       bool(f["if_anomaly"]),
            "combined_anomaly": combined,
            "z_score_max":      float(s["z_score_max"]) if not np.isnan(s["z_score_max"]) else None,
            "if_score":         float(f["if_score"])    if not np.isnan(f["if_score"])    else None,
            "flagged_features": s["flagged_features"],
            "null_feature_count": int(null_counts.loc[ts]),
        })

    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        psycopg2.extras.execute_batch(cur, _UPSERT, records, page_size=500)
        conn.commit()

    n_combined = sum(1 for r in records if r["combined_anomaly"])
    n_stat     = sum(1 for r in records if r["stat_anomaly"])
    n_if       = sum(1 for r in records if r["if_anomaly"])
    log.info("[SAVE] %d rows written → stat=%d  IF=%d  combined=%d",
             len(records), n_stat, n_if, n_combined)


# ── Summary report ────────────────────────────────────────────────────────────

def print_summary(df: pd.DataFrame, stat: pd.DataFrame, isoforest: pd.DataFrame) -> None:
    combined = stat["stat_anomaly"] | isoforest["if_anomaly"]
    n = len(df)

    print()
    print("─" * 60)
    print(f"  Anomaly Detection Summary")
    print(f"  Total rows analysed : {n:,}")
    print(f"  Stat anomalies      : {stat['stat_anomaly'].sum():,}  ({100*stat['stat_anomaly'].mean():.2f}%)")
    print(f"  IF  anomalies       : {isoforest['if_anomaly'].sum():,}  ({100*isoforest['if_anomaly'].mean():.2f}%)")
    print(f"  Combined (union)    : {combined.sum():,}  ({100*combined.mean():.2f}%)")
    print()

    # Top flagged features
    all_flags: list[str] = []
    for flags in stat["flagged_features"]:
        all_flags.extend(flags)
    if all_flags:
        from collections import Counter
        top = Counter(all_flags).most_common(10)
        print("  Top flagged features (statistical):")
        for feat, cnt in top:
            print(f"    {feat:<40} {cnt:>5} flags ({100*cnt/n:.2f}%)")
    print("─" * 60)
    print()


# ── CLI ───────────────────────────────────────────────────────────────────────

def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description="Anomaly detection on cogen_readings")
    p.add_argument("--machine-id",    required=True, help="e.g. kilani-cogen")
    p.add_argument("--start",         default=None,  help="Start date YYYY-MM-DD (optional)")
    p.add_argument("--end",           default=None,  help="End date YYYY-MM-DD (optional)")
    p.add_argument("--window-size",   type=int, default=DEFAULT_WINDOW,
                   help=f"Rolling window size in rows (default: {DEFAULT_WINDOW} ≈ 2 weeks)")
    p.add_argument("--contamination", type=float, default=DEFAULT_CONTAM,
                   help=f"Expected anomaly fraction for IF (default: {DEFAULT_CONTAM})")
    p.add_argument("--skip-if",       action="store_true",
                   help="Skip Isolation Forest (run statistical method only — faster)")
    return p.parse_args()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    args = _parse_args()

    log.info("=" * 60)
    log.info("Anomaly detection — machine: %s", args.machine_id)
    log.info("  Window    : %d rows", args.window_size)
    log.info("  Contamin. : %.3f", args.contamination)
    log.info("=" * 60)

    ensure_table()

    df = load_data(args.machine_id, args.start, args.end)
    if df.empty:
        log.error("No data found for machine_id=%s in the specified range.", args.machine_id)
        sys.exit(1)

    stat_results = stat_detect(df, window=args.window_size)

    if args.skip_if:
        if_results = pd.DataFrame({
            "if_score":   np.zeros(len(df)),
            "if_anomaly": np.zeros(len(df), dtype=bool),
        }, index=df.index)
        log.info("[IF] Skipped by --skip-if flag")
    else:
        if_results = if_detect(df, window=args.window_size, contamination=args.contamination)

    print_summary(df, stat_results, if_results)
    save_results(df, stat_results, if_results, args.machine_id)

    log.info("Done. Results in table: cogen_anomaly_scores")


if __name__ == "__main__":
    main()
