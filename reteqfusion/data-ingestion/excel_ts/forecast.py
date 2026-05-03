"""Generate anomaly-aware short- and long-term CO2 forecasts for cogen data.

This script joins raw cogen readings with anomaly flags, imputes suspect points,
standardizes the short-term target for ARIMA, aggregates daily CO2 averages for
Prophet, and upserts forecasts into ``cogen_forecasts``.

Usage
-----
python forecast.py --machine-id kilani-cogen
python forecast.py --machine-id kilani-cogen --history-days 60 --prophet-periods 14
"""

import argparse
import logging
import sys
import warnings
from dataclasses import dataclass
from typing import Any, Optional

import numpy as np
import pandas as pd
import psycopg2
import psycopg2.extras
from sklearn.preprocessing import StandardScaler

from config import DSN
from db_setup import ensure_tables

log = logging.getLogger(__name__)

EMISSION_FACTOR_KG_PER_NM3 = 1.96
TARGET_COL = "gaz_debit_nm3h"
CO2_RATE_COL = "co2_rate_kgph"
SHORT_MODEL_NAME = "arima"
LONG_MODEL_NAME = "polyreg"
SHORT_TARGET_METRIC = CO2_RATE_COL
LONG_TARGET_METRIC = CO2_RATE_COL
SHORT_MIN_POINTS = 72
ARIMA_N_STEPS = 10          # steps to forecast ahead
ARIMA_TEST_FRAC = 0.20      # fraction of short series used as hold-out
ARIMA_MIN_TRAIN = 40        # min training points required per CV fold
ARIMA_CV_FOLDS = 3          # rolling-window folds for backtesting
POLYREG_MAX_DEGREE = 4      # maximum polynomial degree to try
POLYREG_HOLD_OUT = 14       # days held out for degree selection

ANOMALY_META_COLS = {
    "stat_anomaly",
    "if_anomaly",
    "combined_anomaly",
    "z_score_max",
    "if_score",
    "flagged_features",
    "null_feature_count",
}
NON_FEATURE_COLS = {"ts", "machine_id", "source_file"} | ANOMALY_META_COLS

UPSERT_SQL = """
INSERT INTO cogen_forecasts (
    machine_id, model_name, target_metric, series_grain, forecast_ts,
    horizon_index, horizon_label, yhat, yhat_lower, yhat_upper,
    train_start, train_end, generated_at, actual_value, metadata
)
VALUES (
    %(machine_id)s, %(model_name)s, %(target_metric)s, %(series_grain)s, %(forecast_ts)s,
    %(horizon_index)s, %(horizon_label)s, %(yhat)s, %(yhat_lower)s, %(yhat_upper)s,
    %(train_start)s, %(train_end)s, %(generated_at)s, %(actual_value)s, %(metadata)s
)
ON CONFLICT (machine_id, model_name, target_metric, series_grain, forecast_ts)
DO UPDATE SET
    horizon_index = EXCLUDED.horizon_index,
    horizon_label = EXCLUDED.horizon_label,
    yhat = EXCLUDED.yhat,
    yhat_lower = EXCLUDED.yhat_lower,
    yhat_upper = EXCLUDED.yhat_upper,
    train_start = EXCLUDED.train_start,
    train_end = EXCLUDED.train_end,
    generated_at = EXCLUDED.generated_at,
    actual_value = EXCLUDED.actual_value,
    metadata = EXCLUDED.metadata;
"""


@dataclass
class PreparedData:
    cadence: pd.Timedelta
    cleaned_frame: pd.DataFrame
    short_series: pd.Series
    short_series_scaled: pd.Series
    scaler: StandardScaler
    daily_series: pd.Series
    stats: dict[str, Any]


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Generate anomaly-aware ARIMA and polynomial regression forecasts for approximate CO2."
    )
    parser.add_argument(
        "--machine-id",
        required=True,
        help="Logical machine identifier stored in cogen_readings.",
    )
    parser.add_argument(
        "--start",
        help="Optional inclusive lower timestamp bound for loading source data.",
    )
    parser.add_argument(
        "--end",
        help="Optional inclusive upper timestamp bound for loading source data.",
    )
    parser.add_argument(
        "--history-days",
        type=int,
        default=45,
        help="Recent history window used for ARIMA training.",
    )
    parser.add_argument(
        "--prophet-periods",
        type=int,
        default=14,
        help="Number of future daily periods to forecast with polynomial regression.",
    )
    parser.add_argument(
        "--max-impute-steps",
        type=int,
        default=6,
        help="Maximum consecutive cadence steps to interpolate before backfill/forward-fill.",
    )
    parser.add_argument(
        "--min-days",
        type=int,
        default=30,
        help="Minimum number of daily observations required for Prophet.",
    )
    parser.add_argument(
        "--daily-min-coverage",
        type=float,
        default=0.10,
        help="Minimum daily coverage ratio required to keep a day for Prophet training.",
    )
    return parser.parse_args()


def _normalize_flagged_features(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, float) and np.isnan(value):
        return []
    if isinstance(value, (list, tuple)):
        return [str(item) for item in value if item]
    if isinstance(value, str):
        stripped = value.strip().strip("{}")
        if not stripped:
            return []
        return [item.strip().strip('"') for item in stripped.split(",") if item.strip()]
    return []


def _infer_cadence(index: pd.DatetimeIndex) -> pd.Timedelta:
    deltas = index.to_series().diff().dropna()
    deltas = deltas[deltas > pd.Timedelta(0)]
    if deltas.empty:
        raise ValueError("Unable to infer cadence from fewer than 2 timestamps")

    cadence_minutes = deltas.dt.total_seconds().div(60).round().astype(int)
    cadence_minutes = cadence_minutes[cadence_minutes > 0]
    if cadence_minutes.empty:
        raise ValueError("Unable to infer a positive cadence from source timestamps")

    return pd.Timedelta(minutes=int(cadence_minutes.mode().iloc[0]))


def _format_grain(cadence: pd.Timedelta) -> str:
    total_minutes = int(cadence.total_seconds() // 60)
    if total_minutes % (24 * 60) == 0:
        return f"{total_minutes // (24 * 60)}d"
    if total_minutes % 60 == 0:
        return f"{total_minutes // 60}h"
    return f"{total_minutes}min"


def _to_python_timestamp(value: Optional[pd.Timestamp]) -> Optional[Any]:
    if value is None or pd.isna(value):
        return None
    return value.to_pydatetime()


def _inverse_scale(value: float, scaler: StandardScaler) -> float:
    return float((value * scaler.scale_[0]) + scaler.mean_[0])


def _clip_non_negative(value: float) -> float:
    return max(0.0, float(value))


def _select_recent_contiguous_segment(series: pd.Series, min_points: int) -> pd.Series:
    valid = series.dropna()
    if valid.empty:
        raise ValueError("No valid CO2 target points remain after anomaly-aware preprocessing")

    block_ids = series.isna().cumsum()
    segments: list[pd.Series] = []
    for _, segment in series.groupby(block_ids):
        segment = segment.dropna()
        if not segment.empty:
            segments.append(segment)

    eligible = [segment for segment in segments if len(segment) >= min_points]
    if eligible:
        return max(eligible, key=lambda segment: segment.index.max())

    longest = max(segments, key=len)
    raise ValueError(f"Need at least {min_points} contiguous points for ARIMA, found {len(longest)}")


def load_source_data(machine_id: str, start: Optional[str], end: Optional[str]) -> pd.DataFrame:
    where = ["r.machine_id = %(machine_id)s"]
    params: dict[str, Any] = {"machine_id": machine_id}

    if start:
        where.append("r.ts >= %(start)s")
        params["start"] = start
    if end:
        where.append("r.ts <= %(end)s")
        params["end"] = end

    sql = f"""
        SELECT
            r.*,
            a.stat_anomaly,
            a.if_anomaly,
            a.combined_anomaly,
            a.z_score_max,
            a.if_score,
            a.flagged_features,
            a.null_feature_count
        FROM cogen_readings r
        LEFT JOIN cogen_anomaly_scores a
          ON a.ts = r.ts
         AND a.machine_id = r.machine_id
        WHERE {' AND '.join(where)}
        ORDER BY r.ts
    """

    with psycopg2.connect(DSN) as conn:
        df = pd.read_sql(sql, conn, params=params, parse_dates=["ts"])

    if df.empty:
        raise ValueError(f"No source rows found for machine_id={machine_id!r}")

    df = df.sort_values("ts").reset_index(drop=True)
    df["flagged_features"] = df["flagged_features"].apply(_normalize_flagged_features)
    df["combined_anomaly"] = df["combined_anomaly"].fillna(False).astype(bool)
    df[CO2_RATE_COL] = pd.to_numeric(df[TARGET_COL], errors="coerce") * EMISSION_FACTOR_KG_PER_NM3

    log.info(
        "[LOAD] %d rows, anomalies=%d, range %s -> %s",
        len(df),
        int(df["combined_anomaly"].sum()),
        df["ts"].min(),
        df["ts"].max(),
    )
    return df


def prepare_data(
    df: pd.DataFrame,
    history_days: int,
    max_impute_steps: int,
    min_days: int,
    daily_min_coverage: float,
) -> PreparedData:
    indexed = df.set_index("ts").sort_index()
    cadence = _infer_cadence(indexed.index)

    feature_cols = [
        column
        for column in indexed.columns
        if column not in NON_FEATURE_COLS and pd.api.types.is_numeric_dtype(indexed[column])
    ]

    cleaned = indexed.copy()
    anomaly_rows = cleaned["combined_anomaly"].fillna(False)

    if anomaly_rows.any():
        cleaned.loc[anomaly_rows, TARGET_COL] = np.nan
        cleaned.loc[anomaly_rows, CO2_RATE_COL] = np.nan

    flagged_value_count = 0
    flagged_target_rows = 0
    for ts, features in cleaned.loc[cleaned["flagged_features"].map(bool), "flagged_features"].items():
        for feature in features:
            if feature in cleaned.columns:
                cleaned.at[ts, feature] = np.nan
                flagged_value_count += 1
                if feature == TARGET_COL:
                    cleaned.at[ts, CO2_RATE_COL] = np.nan
                    flagged_target_rows += 1

    aligned_index = cleaned.index.floor(cadence)
    aligned_numeric = (
        cleaned[feature_cols]
        .apply(pd.to_numeric, errors="coerce")
        .groupby(aligned_index)
        .last()
        .sort_index()
    )

    full_index = pd.date_range(
        start=aligned_numeric.index.min(),
        end=aligned_numeric.index.max(),
        freq=cadence,
    )
    regularized = aligned_numeric.reindex(full_index)
    regularized.index.name = "ts"

    numeric_frame = regularized.copy()
    missing_before_impute = int(numeric_frame.isna().sum().sum())
    target_missing_before = int(numeric_frame[CO2_RATE_COL].isna().sum())

    numeric_frame = numeric_frame.interpolate(
        method="time",
        limit=max_impute_steps,
        limit_direction="both",
    )
    numeric_frame = numeric_frame.bfill(limit=max_impute_steps).ffill(limit=max_impute_steps)

    regularized = numeric_frame
    regularized["machine_id"] = df["machine_id"].iloc[0]

    recent_cutoff = regularized.index.max() - pd.Timedelta(days=history_days)
    recent_candidate = regularized.loc[regularized.index >= recent_cutoff, CO2_RATE_COL].copy()
    if recent_candidate.dropna().empty:
        recent_candidate = regularized[CO2_RATE_COL].copy()
    short_series = _select_recent_contiguous_segment(recent_candidate, SHORT_MIN_POINTS)

    scaler = StandardScaler()
    short_scaled_values = scaler.fit_transform(short_series.to_frame()).ravel()
    short_series_scaled = pd.Series(
        short_scaled_values,
        index=short_series.index,
        name=f"{CO2_RATE_COL}_scaled",
    )

    daily_series = regularized[CO2_RATE_COL].resample("D").mean()
    daily_coverage = regularized[CO2_RATE_COL].notna().astype(float).resample("D").mean()
    last_ts = regularized.index.max()
    today_start = last_ts.normalize()
    if last_ts + cadence < today_start + pd.Timedelta(days=1):
        daily_series = daily_series[daily_series.index <= today_start]
        daily_coverage = daily_coverage[daily_coverage.index <= today_start]

    daily_mask = daily_series.notna() & (daily_coverage >= daily_min_coverage)
    daily_series = daily_series[daily_mask]
    daily_coverage = daily_coverage[daily_mask]

    if len(daily_series) < min_days:
        raise ValueError(
            f"Need at least {min_days} daily points for long-term forecasting after coverage filtering, found {len(daily_series)}"
        )

    stats = {
        "rows_loaded": int(len(df)),
        "rows_aligned": int(len(aligned_numeric)),
        "rows_regularized": int(len(regularized)),
        "combined_anomaly_rows": int(anomaly_rows.sum()),
        "flagged_value_count": flagged_value_count,
        "flagged_target_rows": flagged_target_rows,
        "missing_values_before_impute": missing_before_impute,
        "target_missing_before_impute": target_missing_before,
        "cadence_minutes": int(cadence.total_seconds() // 60),
        "short_points": int(len(short_series)),
        "daily_points": int(len(daily_series)),
        "daily_min_coverage": float(daily_coverage.min()),
        "daily_median_coverage": float(daily_coverage.median()),
    }

    log.info(
        "[PREP] cadence=%s, short_points=%d, daily_points=%d, target_missing_before=%d",
        cadence,
        len(short_series),
        len(daily_series),
        target_missing_before,
    )

    return PreparedData(
        cadence=cadence,
        cleaned_frame=regularized,
        short_series=short_series,
        short_series_scaled=short_series_scaled,
        scaler=scaler,
        daily_series=daily_series,
        stats=stats,
    )


def _arima_rolling_mae(
    series: pd.Series,
    order: tuple[int, int, int],
    n_folds: int,
    min_train: int,
    n_steps: int,
) -> float:
    """Rolling-window backtesting MAE for a given ARIMA order.

    Splits the series into ``n_folds`` successive train/test windows.
    Each test segment has ``n_steps`` points.  Returns mean MAE across folds;
    returns +inf if the model fails on any fold.
    """
    try:
        from statsmodels.tsa.arima.model import ARIMA
    except ImportError as exc:
        raise ImportError("statsmodels required") from exc

    vals = series.values.astype(float)
    n = len(vals)
    # Anchor the last fold so its test window ends exactly at the series tail
    fold_errors: list[float] = []
    for fold in range(n_folds):
        # Walk backwards: fold 0 = latest window, fold k = earlier window
        test_end = n - fold * n_steps
        test_start = test_end - n_steps
        train_end = test_start
        if train_end < min_train or test_start < 0:
            continue
        train = vals[:train_end]
        test = vals[test_start:test_end]
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fit = ARIMA(
                    train,
                    order=order,
                    enforce_stationarity=False,
                    enforce_invertibility=False,
                ).fit()
                preds = fit.get_forecast(steps=n_steps).predicted_mean
            mae = float(np.mean(np.abs(preds - test)))
            fold_errors.append(mae)
        except (ValueError, TypeError, RuntimeError, ZeroDivisionError, np.linalg.LinAlgError):
            return np.inf
    return float(np.mean(fold_errors)) if fold_errors else np.inf


def select_arima_order(
    series_scaled: pd.Series,
    n_steps: int = ARIMA_N_STEPS,
    n_folds: int = ARIMA_CV_FOLDS,
    min_train: int = ARIMA_MIN_TRAIN,
) -> tuple[tuple[int, int, int], dict[str, Any]]:
    """Grid-search ARIMA orders using rolling-window backtesting MAE.

    Candidate grid: p in 0..3, d in 0..1, q in 0..3.
    Returns the best order and a diagnostics dict that records every
    candidate's MAE for inspection.
    """
    log.info(
        "[ARIMA-CV] Backtesting %d-fold, n_steps=%d, series_len=%d …",
        n_folds, n_steps, len(series_scaled),
    )
    candidates: list[tuple[float, tuple[int, int, int]]] = []
    for p in range(4):
        for d in range(2):
            for q in range(4):
                if p == 0 and d == 0 and q == 0:
                    continue
                order = (p, d, q)
                mae = _arima_rolling_mae(
                    series_scaled, order, n_folds=n_folds,
                    min_train=min_train, n_steps=n_steps,
                )
                candidates.append((mae, order))
                log.debug("[ARIMA-CV]   order=%s  MAE=%.5f", order, mae)

    candidates.sort(key=lambda x: x[0])
    best_mae, best_order = candidates[0]
    if not np.isfinite(best_mae):
        raise RuntimeError("ARIMA backtesting found no finite-MAE order")

    log.info(
        "[ARIMA-CV] Best order=%s  MAE=%.5f  (vs next: %s  MAE=%.5f)",
        best_order, best_mae,
        candidates[1][1] if len(candidates) > 1 else "–",
        candidates[1][0] if len(candidates) > 1 else float("nan"),
    )
    cv_diagnostics = {
        "best_order": list(best_order),
        "best_cv_mae": round(best_mae, 6),
        "n_folds": n_folds,
        "n_steps_per_fold": n_steps,
        "top5": [{"order": list(o), "mae": round(m, 6)} for m, o in candidates[:5]],
    }
    return best_order, cv_diagnostics


def fit_arima(
    series_scaled: pd.Series,
    order: tuple[int, int, int],
    n_steps: int = ARIMA_N_STEPS,
) -> Any:
    """Fit the chosen ARIMA order on the full series and return the fitted result."""
    try:
        from statsmodels.tsa.arima.model import ARIMA
    except ImportError as exc:
        raise ImportError("statsmodels required") from exc

    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        result = ARIMA(
            series_scaled,
            order=order,
            enforce_stationarity=False,
            enforce_invertibility=False,
        ).fit()
    return result


def build_arima_records(
    machine_id: str,
    prepared: PreparedData,
    model_result: Any,
    order: tuple[int, int, int],
    cv_diagnostics: dict[str, Any],
    generated_at: pd.Timestamp,
    n_steps: int = ARIMA_N_STEPS,
) -> list[dict[str, Any]]:
    """Build one DB record per forecast horizon step (1 … n_steps)."""
    forecast = model_result.get_forecast(steps=n_steps)
    means = forecast.predicted_mean.values
    conf = forecast.conf_int().values  # shape (n_steps, 2)

    grain = _format_grain(prepared.cadence)
    train_start = _to_python_timestamp(prepared.short_series.index.min())
    train_end = _to_python_timestamp(prepared.short_series.index.max())
    base_metadata = {
        **prepared.stats,
        "order": list(order),
        "aic": float(model_result.aic),
        "cv": cv_diagnostics,
    }

    records: list[dict[str, Any]] = []
    for i in range(n_steps):
        horizon = i + 1
        forecast_ts = prepared.short_series.index[-1] + prepared.cadence * horizon
        records.append({
            "machine_id": machine_id,
            "model_name": SHORT_MODEL_NAME,
            "target_metric": SHORT_TARGET_METRIC,
            "series_grain": grain,
            "forecast_ts": _to_python_timestamp(forecast_ts),
            "horizon_index": horizon,
            "horizon_label": f"step_{horizon:02d}",
            "yhat": _clip_non_negative(_inverse_scale(float(means[i]), prepared.scaler)),
            "yhat_lower": _clip_non_negative(_inverse_scale(float(conf[i, 0]), prepared.scaler)),
            "yhat_upper": _clip_non_negative(_inverse_scale(float(conf[i, 1]), prepared.scaler)),
            "train_start": train_start,
            "train_end": train_end,
            "generated_at": _to_python_timestamp(generated_at),
            "actual_value": None,
            "metadata": psycopg2.extras.Json({**base_metadata, "horizon": horizon}),
        })
    return records


def fit_polyreg_daily(
    daily_series: pd.Series,
    periods: int,
    hold_out: int = POLYREG_HOLD_OUT,
    max_degree: int = POLYREG_MAX_DEGREE,
) -> pd.DataFrame:
    """Polynomial regression on day-index with hold-out MAE degree selection."""
    series = daily_series.dropna()
    if len(series) < 2:
        raise ValueError("Need at least 2 daily points for polynomial regression")

    x = np.arange(len(series), dtype=float)
    y = series.values.astype(float)

    # Degree selection via hold-out on the last `hold_out` days
    hold = min(hold_out, max(1, len(series) // 5))
    x_train, x_val = x[:-hold], x[-hold:]
    y_train, y_val = y[:-hold], y[-hold:]

    best_deg, best_mae = 1, np.inf
    for deg in range(1, max_degree + 1):
        if len(x_train) <= deg:
            continue
        try:
            coeffs = np.polyfit(x_train, y_train, deg)
            pred = np.polyval(coeffs, x_val)
            mae = float(np.mean(np.abs(pred - y_val)))
            if mae < best_mae:
                best_mae, best_deg = mae, deg
        except (np.linalg.LinAlgError, ValueError):
            continue

    log.info(
        "[POLYREG] degree=%d  hold-out MAE=%.4f  series_len=%d  periods=%d",
        best_deg, best_mae, len(series), periods,
    )

    # Fit on full series with selected degree
    coeffs = np.polyfit(x, y, best_deg)
    x_future = np.arange(len(series), len(series) + periods, dtype=float)
    yhat = np.polyval(coeffs, x_future)
    resid_std = float(np.std(y - np.polyval(coeffs, x)))
    ci = 1.96 * resid_std

    last_date = series.index[-1]
    dates = pd.date_range(last_date + pd.Timedelta(days=1), periods=periods, freq="D")
    return pd.DataFrame({
        "ds": dates,
        "yhat": yhat,
        "yhat_lower": yhat - ci,
        "yhat_upper": yhat + ci,
        "degree": best_deg,
        "hold_out_mae": best_mae,
    })


def build_polyreg_records(
    machine_id: str,
    prepared: PreparedData,
    forecast_df: pd.DataFrame,
    generated_at: pd.Timestamp,
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    degree = int(forecast_df["degree"].iloc[0])
    hold_out_mae = float(forecast_df["hold_out_mae"].iloc[0])
    base_metadata = {
        **prepared.stats,
        "history_days": int(len(prepared.daily_series)),
        "degree": degree,
        "hold_out_mae": round(hold_out_mae, 6),
    }
    train_start = _to_python_timestamp(prepared.daily_series.index.min())
    train_end = _to_python_timestamp(prepared.daily_series.index.max())

    for i, row in enumerate(forecast_df.itertuples(index=False)):
        forecast_ts = pd.Timestamp(row.ds)
        records.append({
            "machine_id": machine_id,
            "model_name": LONG_MODEL_NAME,
            "target_metric": LONG_TARGET_METRIC,
            "series_grain": "day",
            "forecast_ts": _to_python_timestamp(forecast_ts),
            "horizon_index": i + 1,
            "horizon_label": forecast_ts.strftime("%Y-%m-%d"),
            "yhat": _clip_non_negative(float(row.yhat)),
            "yhat_lower": _clip_non_negative(float(row.yhat_lower)),
            "yhat_upper": _clip_non_negative(float(row.yhat_upper)),
            "train_start": train_start,
            "train_end": train_end,
            "generated_at": _to_python_timestamp(generated_at),
            "actual_value": None,
            "metadata": psycopg2.extras.Json({**base_metadata, "horizon": i + 1}),
        })

    return records


def save_forecasts(records: list[dict[str, Any]]) -> None:
    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        psycopg2.extras.execute_batch(cur, UPSERT_SQL, records, page_size=100)
        conn.commit()

    log.info("[SAVE] Upserted %d forecast rows", len(records))


def cleanup_legacy_rows(machine_id: str) -> None:
    """Remove stale forecast rows written by earlier script versions."""
    stmts = [
        # Old monthly Prophet rows, wrong metric, and all legacy prophet day rows
        (
            """DELETE FROM cogen_forecasts
               WHERE machine_id = %(mid)s AND model_name = 'prophet'""",
            "legacy Prophet rows (replaced by polyreg)",
        ),
        # Old single-step ARIMA rows (horizon_label = 'next_step')
        (
            """DELETE FROM cogen_forecasts
               WHERE machine_id = %(mid)s AND model_name = 'arima'
                 AND horizon_label = 'next_step'""",
            "legacy ARIMA next_step rows",
        ),
    ]
    with psycopg2.connect(DSN) as conn, conn.cursor() as cur:
        for sql, label in stmts:
            cur.execute(sql, {"mid": machine_id})
            if cur.rowcount:
                log.info("[CLEANUP] Removed %d %s", cur.rowcount, label)
        conn.commit()


def print_summary(
    machine_id: str,
    prepared: PreparedData,
    order: tuple[int, int, int],
    cv_diagnostics: dict[str, Any],
    arima_records: list[dict[str, Any]],
    polyreg_records: list[dict[str, Any]],
) -> None:
    poly_meta = polyreg_records[0]["metadata"].adapted
    print()
    print("=" * 72)
    print("Cogen Forecast Summary")
    print("=" * 72)
    print(f"Machine                    : {machine_id}")
    print(f"Cadence                    : {prepared.cadence}")
    print(f"Rows loaded                : {prepared.stats['rows_loaded']:,}")
    print(f"Regularized rows           : {prepared.stats['rows_regularized']:,}")
    print(f"Combined anomaly rows      : {prepared.stats['combined_anomaly_rows']:,}")
    print(f"Flagged values nulled      : {prepared.stats['flagged_value_count']:,}")
    print(f"Target missing pre-impute  : {prepared.stats['target_missing_before_impute']:,}")
    print(f"ARIMA order (CV-selected)  : {order}")
    print(f"ARIMA CV MAE (scaled)      : {cv_diagnostics['best_cv_mae']:.5f}")
    print(f"ARIMA steps forecast       : {len(arima_records)}")
    print(f"ARIMA step-1 ts            : {arima_records[0]['forecast_ts']}")
    print(f"ARIMA step-1 CO2 (kg/h)    : {arima_records[0]['yhat']:.2f}")
    print(f"ARIMA step-10 CO2 (kg/h)   : {arima_records[-1]['yhat']:.2f}")
    print(f"PolyReg degree (selected)  : {poly_meta.get('degree', '?')}")
    print(f"PolyReg hold-out MAE       : {poly_meta.get('hold_out_mae', float('nan')):.5f}")
    print(f"PolyReg days forecast      : {len(polyreg_records)}")
    print(f"Daily min coverage         : {prepared.stats['daily_min_coverage']:.2%}")
    print(f"PolyReg first day          : {polyreg_records[0]['horizon_label']}")
    print(f"PolyReg first yhat (kg/h)  : {polyreg_records[0]['yhat']:.2f}")
    print("=" * 72)
    print()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)-8s %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
        stream=sys.stdout,
    )
    args = _parse_args()

    ensure_tables()
    df = load_source_data(args.machine_id, args.start, args.end)
    prepared = prepare_data(
        df,
        history_days=args.history_days,
        max_impute_steps=args.max_impute_steps,
        min_days=args.min_days,
        daily_min_coverage=args.daily_min_coverage,
    )

    order, cv_diagnostics = select_arima_order(prepared.short_series_scaled)
    arima_result = fit_arima(prepared.short_series_scaled, order)
    generated_at = pd.Timestamp.now(tz="UTC")
    arima_records = build_arima_records(
        args.machine_id, prepared, arima_result, order, cv_diagnostics, generated_at
    )

    polyreg_forecast = fit_polyreg_daily(prepared.daily_series, args.prophet_periods)
    polyreg_records = build_polyreg_records(
        args.machine_id, prepared, polyreg_forecast, generated_at
    )

    cleanup_legacy_rows(args.machine_id)
    save_forecasts([*arima_records, *polyreg_records])
    print_summary(
        args.machine_id,
        prepared,
        order,
        cv_diagnostics,
        arima_records,
        polyreg_records,
    )


if __name__ == "__main__":
    main()