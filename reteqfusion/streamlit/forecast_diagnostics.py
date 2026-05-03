from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import psycopg2
import streamlit as st


ROOT_DIR = Path(__file__).resolve().parents[1]
FORECAST_DIR = ROOT_DIR / "data-ingestion" / "excel_ts"
if str(FORECAST_DIR) not in sys.path:
    sys.path.insert(0, str(FORECAST_DIR))

from forecast import (  # noqa: E402
    ARIMA_CV_FOLDS,
    ARIMA_MIN_TRAIN,
    ARIMA_N_STEPS,
    CO2_RATE_COL,
    POLYREG_HOLD_OUT,
    POLYREG_MAX_DEGREE,
    _clip_non_negative,
    fit_arima,
    fit_polyreg_daily,
    load_source_data,
    prepare_data,
    select_arima_order,
)


st.set_page_config(
    page_title="ReTeqFusion — Forecast Diagnostics",
    page_icon="📈",
    layout="wide",
    initial_sidebar_state="expanded",
)


def compute_regression_metrics(actual: pd.Series, predicted: pd.Series) -> dict[str, float]:
    aligned = pd.concat([actual.rename("actual"), predicted.rename("predicted")], axis=1).dropna()
    if aligned.empty:
        return {"mae": np.nan, "rmse": np.nan, "mape_pct": np.nan, "bias": np.nan}

    error = aligned["predicted"] - aligned["actual"]
    mae = float(np.mean(np.abs(error)))
    rmse = float(np.sqrt(np.mean(np.square(error))))
    non_zero = aligned["actual"].replace(0, np.nan).dropna()
    if non_zero.empty:
        mape_pct = np.nan
    else:
        base = aligned.loc[non_zero.index]
        mape_pct = float(np.mean(np.abs((base["predicted"] - base["actual"]) / base["actual"])) * 100)
    bias = float(np.mean(error))
    return {"mae": mae, "rmse": rmse, "mape_pct": mape_pct, "bias": bias}


@st.cache_data(show_spinner=False)
def load_prepared_dataset(
    machine_id: str,
    history_days: int,
    max_impute_steps: int,
    min_days: int,
    daily_min_coverage: float,
) -> Any:
    source = load_source_data(machine_id, None, None)
    prepared = prepare_data(
        source,
        history_days=history_days,
        max_impute_steps=max_impute_steps,
        min_days=min_days,
        daily_min_coverage=daily_min_coverage,
    )
    return source, prepared


def arima_train_test_diagnostics(prepared: Any, n_steps: int) -> dict[str, Any]:
    series = prepared.short_series.copy()
    if len(series) <= n_steps + ARIMA_MIN_TRAIN:
        raise ValueError(
            f"Not enough short-term points for ARIMA diagnostics: need more than {n_steps + ARIMA_MIN_TRAIN}, got {len(series)}"
        )

    train = series.iloc[:-n_steps].copy()
    test = series.iloc[-n_steps:].copy()

    train_mean = float(train.mean())
    train_std = float(train.std(ddof=0))
    if train_std <= 0:
        raise ValueError("Training split has zero variance; ARIMA diagnostics are not meaningful")

    train_scaled = pd.Series(
        (train.values - train_mean) / train_std,
        index=train.index,
        name=f"{CO2_RATE_COL}_scaled",
    )

    order, cv_info = select_arima_order(
        train_scaled,
        n_steps=n_steps,
        n_folds=ARIMA_CV_FOLDS,
        min_train=ARIMA_MIN_TRAIN,
    )
    result = fit_arima(train_scaled, order, n_steps=n_steps)
    forecast = result.get_forecast(steps=n_steps)
    pred_scaled = pd.Series(forecast.predicted_mean.values, index=test.index, name="prediction")
    conf = forecast.conf_int().values

    predicted = pd.Series(
        [_clip_non_negative((value * train_std) + train_mean) for value in pred_scaled.values],
        index=test.index,
        name="prediction",
    )
    lower = pd.Series(
        [_clip_non_negative((value * train_std) + train_mean) for value in conf[:, 0]],
        index=test.index,
        name="lower",
    )
    upper = pd.Series(
        [_clip_non_negative((value * train_std) + train_mean) for value in conf[:, 1]],
        index=test.index,
        name="upper",
    )

    metrics = compute_regression_metrics(test, predicted)
    residuals = test - predicted
    return {
        "train": train,
        "test": test,
        "predicted": predicted,
        "lower": lower,
        "upper": upper,
        "order": order,
        "cv_info": cv_info,
        "metrics": metrics,
        "residuals": residuals,
    }


def polyreg_train_test_diagnostics(prepared: Any, horizon_days: int) -> dict[str, Any]:
    series = prepared.daily_series.copy()
    min_required = horizon_days + POLYREG_HOLD_OUT + 2
    if len(series) <= min_required:
        raise ValueError(
            f"Not enough daily points for PolyReg diagnostics: need more than {min_required}, got {len(series)}"
        )

    train = series.iloc[:-horizon_days].copy()
    test = series.iloc[-horizon_days:].copy()

    forecast_df = fit_polyreg_daily(train, periods=horizon_days)
    degree = int(forecast_df["degree"].iloc[0])
    hold_out_mae = float(forecast_df["hold_out_mae"].iloc[0])

    predicted = pd.Series(
        [_clip_non_negative(float(v)) for v in forecast_df["yhat"].tolist()],
        index=test.index,
        name="prediction",
    )
    lower = pd.Series(
        [_clip_non_negative(float(v)) for v in forecast_df["yhat_lower"].tolist()],
        index=test.index,
        name="lower",
    )
    upper = pd.Series(
        [_clip_non_negative(float(v)) for v in forecast_df["yhat_upper"].tolist()],
        index=test.index,
        name="upper",
    )
    metrics = compute_regression_metrics(test, predicted)
    residuals = test - predicted
    return {
        "train": train,
        "test": test,
        "predicted": predicted,
        "lower": lower,
        "upper": upper,
        "degree": degree,
        "hold_out_mae": hold_out_mae,
        "metrics": metrics,
        "residuals": residuals,
    }


def plot_train_test_forecast(
    train: pd.Series,
    test: pd.Series,
    predicted: pd.Series,
    lower: pd.Series,
    upper: pd.Series,
    title: str,
) -> go.Figure:
    fig = go.Figure()
    fig.add_trace(go.Scatter(
        x=train.index, y=train.values,
        mode="lines", name="Train",
        line=dict(color="#1f77b4", width=2),
    ))
    fig.add_trace(go.Scatter(
        x=test.index, y=test.values,
        mode="lines+markers", name="Test (actual)",
        line=dict(color="#2ecc71", width=2),
        marker=dict(size=7),
    ))
    fig.add_trace(go.Scatter(
        x=predicted.index, y=predicted.values,
        mode="lines+markers", name="Prediction",
        line=dict(color="#e74c3c", width=2),
        marker=dict(size=7, symbol="diamond"),
    ))
    fig.add_trace(go.Scatter(
        x=lower.index, y=lower.values,
        mode="lines", name="Lower CI",
        line=dict(color="#f39c12", dash="dash", width=1),
    ))
    fig.add_trace(go.Scatter(
        x=upper.index, y=upper.values,
        mode="lines", name="Upper CI",
        line=dict(color="#f39c12", dash="dash", width=1),
        fill="tonexty",
        fillcolor="rgba(243, 156, 18, 0.12)",
    ))
    fig.update_layout(
        title=title,
        height=460,
        template="plotly_dark",
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
        margin=dict(l=20, r=20, t=60, b=20),
        yaxis_title="CO2 rate (kg/h)",
    )
    return fig


def plot_residuals(residuals: pd.Series, title: str) -> go.Figure:
    fig = make_subplots(rows=1, cols=2, subplot_titles=("Residuals over time", "Residual distribution"))
    fig.add_trace(
        go.Scatter(
            x=residuals.index,
            y=residuals.values,
            mode="lines+markers",
            name="Residual",
            line=dict(color="#9b59b6", width=2),
        ),
        row=1,
        col=1,
    )
    fig.add_hline(y=0, line_dash="dash", line_color="#95a5a6", row=1, col=1)
    fig.add_trace(
        go.Histogram(
            x=residuals.values,
            nbinsx=min(12, max(6, len(residuals))),
            name="Residual dist",
            marker_color="#3498db",
        ),
        row=1,
        col=2,
    )
    fig.update_layout(
        title=title,
        height=360,
        template="plotly_dark",
        showlegend=False,
        margin=dict(l=20, r=20, t=60, b=20),
    )
    return fig


def render_metric_row(metrics: dict[str, float], prefix: str) -> None:
    cols = st.columns(4)
    cols[0].metric(f"{prefix} MAE", f"{metrics['mae']:.2f} kg/h")
    cols[1].metric(f"{prefix} RMSE", f"{metrics['rmse']:.2f} kg/h")
    cols[2].metric(f"{prefix} MAPE", "n/a" if np.isnan(metrics['mape_pct']) else f"{metrics['mape_pct']:.1f}%")
    cols[3].metric(f"{prefix} Bias", f"{metrics['bias']:.2f} kg/h")


def render_sidebar() -> dict[str, Any]:
    st.sidebar.title("Forecast Diagnostics")
    st.sidebar.caption("ARIMA and polynomial regression train/test diagnostics from TimescaleDB")
    machine_id = st.sidebar.text_input("Machine ID", value="kilani-cogen")
    history_days = st.sidebar.slider("Short-term history days", 15, 120, 45)
    max_impute_steps = st.sidebar.slider("Max impute steps", 1, 24, 6)
    min_days = st.sidebar.slider("Min daily points", 14, 120, 30)
    daily_min_coverage = st.sidebar.slider("Daily min coverage", 0.05, 1.0, 0.10, 0.05)
    arima_steps = st.sidebar.slider("ARIMA test horizon (steps)", 3, 20, ARIMA_N_STEPS)
    long_days = st.sidebar.slider("PolyReg test horizon (days)", 7, 30, 14)
    refresh = st.sidebar.button("Reload from DB", width="stretch", type="primary")
    if refresh:
        st.cache_data.clear()
        st.rerun()
    return {
        "machine_id": machine_id,
        "history_days": history_days,
        "max_impute_steps": max_impute_steps,
        "min_days": min_days,
        "daily_min_coverage": daily_min_coverage,
        "arima_steps": arima_steps,
        "long_days": long_days,
    }


def main() -> None:
    controls = render_sidebar()
    st.title("Time-Series Forecast Diagnostics")
    st.caption("Diagnose the current CO2 forecasting pipeline before export: anomaly-aware cleaning, train/test evaluation, and prediction diagnostics.")

    try:
        source_df, prepared = load_prepared_dataset(
            controls["machine_id"],
            controls["history_days"],
            controls["max_impute_steps"],
            controls["min_days"],
            controls["daily_min_coverage"],
        )
    except (ValueError, RuntimeError, ImportError, psycopg2.Error) as exc:
        st.error(f"Failed to prepare source data: {exc}")
        st.stop()

    header = st.columns(5)
    header[0].metric("Rows loaded", f"{prepared.stats['rows_loaded']:,}")
    header[1].metric("Anomaly rows", f"{prepared.stats['combined_anomaly_rows']:,}")
    header[2].metric("Short points", f"{prepared.stats['short_points']:,}")
    header[3].metric("Daily points", f"{prepared.stats['daily_points']:,}")
    header[4].metric("Cadence", f"{prepared.stats['cadence_minutes']} min")

    st.markdown("### Data Quality")
    quality_cols = st.columns(4)
    quality_cols[0].metric("Target missing pre-impute", f"{prepared.stats['target_missing_before_impute']:,}")
    quality_cols[1].metric("Flagged values nulled", f"{prepared.stats['flagged_value_count']:,}")
    quality_cols[2].metric("Daily min coverage", f"{prepared.stats['daily_min_coverage']:.1%}")
    quality_cols[3].metric("Daily median coverage", f"{prepared.stats['daily_median_coverage']:.1%}")

    tabs = st.tabs(["ARIMA Diagnostics", "PolyReg Diagnostics", "Prepared Series Preview"])

    with tabs[0]:
        try:
            arima_diag = arima_train_test_diagnostics(prepared, controls["arima_steps"])
        except (ValueError, RuntimeError, ImportError, psycopg2.Error) as exc:
            st.error(f"ARIMA diagnostics failed: {exc}")
        else:
            st.subheader("ARIMA model selection and hold-out performance")
            render_metric_row(arima_diag["metrics"], "ARIMA")
            meta_cols = st.columns(3)
            meta_cols[0].metric("Selected order", str(tuple(arima_diag["order"])))
            meta_cols[1].metric("CV folds", f"{arima_diag['cv_info']['n_folds']}")
            meta_cols[2].metric("Forecast horizon", f"{controls['arima_steps']} steps")

            st.plotly_chart(
                plot_train_test_forecast(
                    arima_diag["train"],
                    arima_diag["test"],
                    arima_diag["predicted"],
                    arima_diag["lower"],
                    arima_diag["upper"],
                    "ARIMA train/test split with 10-step forecast",
                ),
                width="stretch",
            )
            st.plotly_chart(
                plot_residuals(arima_diag["residuals"], "ARIMA residual diagnostics"),
                width="stretch",
            )
            st.markdown("#### Backtesting leaderboard")
            st.dataframe(pd.DataFrame(arima_diag["cv_info"]["top5"]), width="stretch")

    with tabs[1]:
        try:
            polyreg_diag = polyreg_train_test_diagnostics(prepared, controls["long_days"])
        except (ValueError, RuntimeError, ImportError, psycopg2.Error) as exc:
            st.error(f"PolyReg diagnostics failed: {exc}")
        else:
            st.subheader("Polynomial Regression daily hold-out performance")
            render_metric_row(polyreg_diag["metrics"], "PolyReg")
            meta_cols = st.columns(3)
            meta_cols[0].metric("Polynomial degree", str(polyreg_diag["degree"]))
            meta_cols[1].metric("Hold-out MAE", f"{polyreg_diag['hold_out_mae']:.2f} kg/h")
            meta_cols[2].metric("Forecast horizon", f"{controls['long_days']} days")

            st.plotly_chart(
                plot_train_test_forecast(
                    polyreg_diag["train"],
                    polyreg_diag["test"],
                    polyreg_diag["predicted"],
                    polyreg_diag["lower"],
                    polyreg_diag["upper"],
                    "PolyReg train/test split with daily forecast",
                ),
                width="stretch",
            )
            st.plotly_chart(
                plot_residuals(polyreg_diag["residuals"], "PolyReg residual diagnostics"),
                width="stretch",
            )

    with tabs[2]:
        st.subheader("Prepared short-term and daily series")
        preview_cols = st.columns(2)
        with preview_cols[0]:
            st.markdown("#### Short-term series")
            st.line_chart(prepared.short_series.rename("co2_rate_kgph"))
            st.dataframe(prepared.short_series.tail(20).rename("co2_rate_kgph"), width="stretch")
        with preview_cols[1]:
            st.markdown("#### Daily series")
            st.line_chart(prepared.daily_series.rename("co2_rate_kgph"))
            st.dataframe(prepared.daily_series.tail(20).rename("co2_rate_kgph"), width="stretch")

        st.markdown("#### Raw source preview")
        columns = ["ts", "machine_id", "gaz_debit_nm3h", "combined_anomaly", "flagged_features", CO2_RATE_COL]
        available = [column for column in columns if column in source_df.columns]
        st.dataframe(source_df[available].tail(50), width="stretch")


if __name__ == "__main__":
    main()