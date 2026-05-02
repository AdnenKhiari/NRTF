"""
ReTeqFusion — AI Model Inspector (Streamlit Dashboard)

Loads the latest training artifacts exported by the server and provides
interactive visualizations of the Isolation Forest anomaly detector:

  - Time-series sensor plots with outlier highlights
  - Anomaly score distribution & thresholds
  - Feature importance (permutation-based)
  - Feature correlation heatmap
  - Outlier detail explorer
  - Per-device breakdown

Run:
    cd reteqfusion/streamlit
    pip install -r requirements.txt
    streamlit run app.py

Artifacts are loaded from the Docker volume. Mount or copy from:
    docker cp reteq-server:/app/ai_models ./ai_models
"""

from __future__ import annotations

import json
import os
import pickle
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import plotly.express as px
import plotly.graph_objects as go
from plotly.subplots import make_subplots
import streamlit as st

# ── Configuration ─────────────────────────────────────────────

DEFAULT_ARTIFACTS_DIR = os.environ.get(
    "RETEQ_ARTIFACTS_DIR",
    str(Path(__file__).parent / "ai_models" / "artifacts"),
)
DEFAULT_MODEL_PATH = os.environ.get(
    "RETEQ_MODEL_PATH",
    str(Path(__file__).parent / "ai_models" / "anomaly_detector.pkl"),
)

BRAND_PRIMARY = "#1f77b4"
BRAND_DANGER  = "#e74c3c"
BRAND_SUCCESS = "#2ecc71"
BRAND_WARNING = "#f39c12"
BRAND_BG      = "#0e1117"

# ── Page Config ───────────────────────────────────────────────

st.set_page_config(
    page_title="ReTeqFusion — AI Model Inspector",
    page_icon="🔬",
    layout="wide",
    initial_sidebar_state="expanded",
)


# ── Data Loading ──────────────────────────────────────────────

@st.cache_data
def load_artifacts(artifacts_dir: str, _cache_buster: float = 0):
    """Load all training artifacts. _cache_buster forces reload."""
    meta_path   = os.path.join(artifacts_dir, "training_metadata.json")
    data_path   = os.path.join(artifacts_dir, "training_data.npz")
    scores_path = os.path.join(artifacts_dir, "training_scores.npz")

    if not all(os.path.exists(p) for p in [meta_path, data_path, scores_path]):
        return None

    with open(meta_path) as f:
        metadata = json.load(f)

    data_npz   = np.load(data_path, allow_pickle=True)
    scores_npz = np.load(scores_path, allow_pickle=True)

    features   = data_npz["features"]
    timestamps = data_npz["timestamps"]
    device_ids = data_npz["device_ids"]
    seq_ids    = data_npz["seq_ids"]
    device_flags = data_npz["device_anomaly_flags"]

    feature_cols = metadata["feature_columns"]

    # Build main DataFrame
    df = pd.DataFrame(features, columns=feature_cols)
    df["timestamp"]    = pd.to_datetime(timestamps, errors="coerce", utc=True)
    df["device_id"]    = device_ids
    df["seq_id"]       = seq_ids
    df["device_anomaly_flag"] = device_flags

    # Scores
    df["anomaly_score"]    = scores_npz["norm_scores"]
    df["raw_score"]        = scores_npz["raw_scores"]
    df["decision_function"] = scores_npz["decision_function"]
    df["label"]            = scores_npz["labels"]  # 1=inlier, -1=outlier
    df["is_outlier"]       = df["label"] == -1

    feature_importances = scores_npz["feature_importances"]

    return {
        "df": df.sort_values("timestamp").reset_index(drop=True),
        "metadata": metadata,
        "feature_cols": feature_cols,
        "feature_importances": feature_importances,
    }


@st.cache_resource
def load_model(model_path: str, _cache_buster: float = 0):
    """Load the sklearn IsolationForest model."""
    if not os.path.exists(model_path):
        return None
    with open(model_path, "rb") as f:
        return pickle.load(f)


# ── Sidebar ───────────────────────────────────────────────────

def render_sidebar(metadata: dict | None) -> dict:
    st.sidebar.image(
        "https://img.icons8.com/?size=80&id=kTTt25v6Drpd&format=png",
        width=50,
    )
    st.sidebar.title("ReTeqFusion")
    st.sidebar.caption("AI Model Inspector")
    st.sidebar.divider()

    # Reload button
    if st.sidebar.button("🔄 Reload Latest Artifacts", use_container_width=True, type="primary"):
        st.cache_data.clear()
        st.cache_resource.clear()
        st.rerun()

    st.sidebar.divider()

    if metadata:
        st.sidebar.markdown("### Model Info")
        st.sidebar.markdown(f"**Trained:** {metadata.get('trained_at', 'N/A')}")
        st.sidebar.markdown(f"**Samples:** {metadata.get('n_samples', 0):,}")
        st.sidebar.markdown(f"**Outliers:** {metadata.get('n_outliers', 0):,} ({metadata.get('outlier_fraction', 0):.1%})")
        st.sidebar.markdown(f"**Features:** {metadata.get('n_features', 0)}")
        st.sidebar.markdown(f"**Contamination:** {metadata.get('contamination', 0)}")
        st.sidebar.markdown(f"**Estimators:** {metadata.get('n_estimators', 0)}")
        st.sidebar.markdown(f"**Devices:** {', '.join(metadata.get('unique_devices', []))}")
        tr = metadata.get("time_range", {})
        st.sidebar.markdown(f"**Range:** {tr.get('start', '?')} → {tr.get('end', '?')}")

    st.sidebar.divider()
    st.sidebar.markdown("### Settings")
    threshold = st.sidebar.slider(
        "Anomaly Score Threshold",
        0.0, 1.0,
        value=metadata.get("threshold", 0.6) if metadata else 0.6,
        step=0.05,
    )
    return {"threshold": threshold}


# ── KPI Header ────────────────────────────────────────────────

def render_kpi_header(df: pd.DataFrame, metadata: dict):
    cols = st.columns(6)
    cols[0].metric("Total Samples", f"{len(df):,}")
    cols[1].metric("Outliers", f"{metadata['n_outliers']:,}", delta=f"{metadata['outlier_fraction']:.1%}")
    cols[2].metric("Inliers", f"{metadata['n_inliers']:,}")
    score_stats = metadata.get("score_stats", {})
    cols[3].metric("Avg Score", f"{score_stats.get('mean', 0):.3f}")
    cols[4].metric("P95 Score", f"{score_stats.get('p95', 0):.3f}")
    cols[5].metric("P99 Score", f"{score_stats.get('p99', 0):.3f}")


# ── Tab: Time Series ─────────────────────────────────────────

def render_timeseries(df: pd.DataFrame, feature_cols: list[str], threshold: float):
    st.subheader("Sensor Time Series with Outlier Highlights")

    selected_features = st.multiselect(
        "Select features to plot",
        feature_cols,
        default=feature_cols[:4],
    )

    if not selected_features:
        st.info("Select at least one feature.")
        return

    n = len(selected_features)
    fig = make_subplots(
        rows=n + 1, cols=1,
        shared_xaxes=True,
        vertical_spacing=0.02,
        row_heights=[1] * n + [0.6],
        subplot_titles=[*selected_features, "Anomaly Score"],
    )

    outliers = df[df["is_outlier"]]
    inliers  = df[~df["is_outlier"]]

    for i, feat in enumerate(selected_features, start=1):
        # Inlier points
        fig.add_trace(go.Scattergl(
            x=inliers["timestamp"], y=inliers[feat],
            mode="lines", name=feat,
            line=dict(width=1, color=BRAND_PRIMARY),
            opacity=0.7,
            showlegend=(i == 1),
            legendgroup="inlier",
        ), row=i, col=1)

        # Outlier points
        fig.add_trace(go.Scattergl(
            x=outliers["timestamp"], y=outliers[feat],
            mode="markers", name="Outlier" if i == 1 else None,
            marker=dict(color=BRAND_DANGER, size=5, symbol="x"),
            showlegend=(i == 1),
            legendgroup="outlier",
        ), row=i, col=1)

        fig.update_yaxes(title_text=feat, row=i, col=1)

    # Anomaly score subplot
    fig.add_trace(go.Scattergl(
        x=df["timestamp"], y=df["anomaly_score"],
        mode="lines", name="Score",
        line=dict(width=1, color=BRAND_WARNING),
        showlegend=False,
    ), row=n + 1, col=1)

    fig.add_hline(
        y=threshold, line_dash="dash", line_color=BRAND_DANGER,
        annotation_text=f"Threshold ({threshold})",
        row=n + 1, col=1,
    )

    fig.update_layout(
        height=250 * (n + 1),
        template="plotly_dark",
        margin=dict(l=60, r=20, t=40, b=30),
        legend=dict(orientation="h", yanchor="bottom", y=1.02, xanchor="right", x=1),
    )
    fig.update_xaxes(title_text="Time (UTC)", row=n + 1, col=1)

    st.plotly_chart(fig, use_container_width=True)


# ── Tab: Score Distribution ──────────────────────────────────

def render_score_distribution(df: pd.DataFrame, metadata: dict, threshold: float):
    st.subheader("Anomaly Score Distribution")

    col1, col2 = st.columns(2)

    with col1:
        fig = go.Figure()

        # Histogram
        fig.add_trace(go.Histogram(
            x=df[~df["is_outlier"]]["anomaly_score"],
            name="Inliers", nbinsx=80,
            marker_color=BRAND_PRIMARY, opacity=0.7,
        ))
        fig.add_trace(go.Histogram(
            x=df[df["is_outlier"]]["anomaly_score"],
            name="Outliers", nbinsx=80,
            marker_color=BRAND_DANGER, opacity=0.8,
        ))

        fig.add_vline(x=threshold, line_dash="dash", line_color=BRAND_WARNING,
                       annotation_text=f"Threshold ({threshold})")

        fig.update_layout(
            title="Score Distribution (Inliers vs Outliers)",
            xaxis_title="Anomaly Score",
            yaxis_title="Count",
            barmode="overlay",
            template="plotly_dark",
            height=400,
        )
        st.plotly_chart(fig, use_container_width=True)

    with col2:
        # Box plot per label
        fig2 = go.Figure()
        fig2.add_trace(go.Box(
            y=df[~df["is_outlier"]]["anomaly_score"],
            name="Inliers", marker_color=BRAND_PRIMARY,
        ))
        fig2.add_trace(go.Box(
            y=df[df["is_outlier"]]["anomaly_score"],
            name="Outliers", marker_color=BRAND_DANGER,
        ))
        fig2.add_hline(y=threshold, line_dash="dash", line_color=BRAND_WARNING)
        fig2.update_layout(
            title="Score Box Plot",
            yaxis_title="Anomaly Score",
            template="plotly_dark",
            height=400,
        )
        st.plotly_chart(fig2, use_container_width=True)

    # Decision function
    st.subheader("Decision Function Distribution")
    fig3 = px.histogram(
        df, x="decision_function", color="is_outlier",
        color_discrete_map={True: BRAND_DANGER, False: BRAND_PRIMARY},
        nbins=80, barmode="overlay", opacity=0.7,
        labels={"decision_function": "Decision Function Value", "is_outlier": "Outlier"},
        template="plotly_dark",
    )
    fig3.update_layout(height=350)
    st.plotly_chart(fig3, use_container_width=True)


# ── Tab: Feature Importance ──────────────────────────────────

def render_feature_importance(feature_cols: list[str], importances: np.ndarray, df: pd.DataFrame):
    st.subheader("Feature Importance (Permutation-based)")

    col1, col2 = st.columns(2)

    with col1:
        imp_df = pd.DataFrame({
            "Feature": feature_cols,
            "Importance": importances,
        }).sort_values("Importance", ascending=True)

        fig = px.bar(
            imp_df, x="Importance", y="Feature", orientation="h",
            color="Importance",
            color_continuous_scale=["#2ecc71", "#f39c12", "#e74c3c"],
            template="plotly_dark",
        )
        fig.update_layout(
            title="Permutation Feature Importance",
            height=400,
            showlegend=False,
        )
        st.plotly_chart(fig, use_container_width=True)

    with col2:
        # Correlation heatmap
        corr = df[feature_cols].corr()
        fig2 = px.imshow(
            corr,
            text_auto=".2f",
            color_continuous_scale="RdBu_r",
            zmin=-1, zmax=1,
            template="plotly_dark",
        )
        fig2.update_layout(
            title="Feature Correlation Matrix",
            height=400,
        )
        st.plotly_chart(fig2, use_container_width=True)

    # Feature distributions: inliers vs outliers
    st.subheader("Feature Distributions: Inliers vs Outliers")
    n_feats = len(feature_cols)
    cols_per_row = 3
    rows_needed = (n_feats + cols_per_row - 1) // cols_per_row

    for row_idx in range(rows_needed):
        cols = st.columns(cols_per_row)
        for col_idx in range(cols_per_row):
            feat_idx = row_idx * cols_per_row + col_idx
            if feat_idx >= n_feats:
                break
            feat = feature_cols[feat_idx]
            with cols[col_idx]:
                fig = go.Figure()
                fig.add_trace(go.Histogram(
                    x=df[~df["is_outlier"]][feat], name="Inlier",
                    marker_color=BRAND_PRIMARY, opacity=0.6, nbinsx=40,
                ))
                fig.add_trace(go.Histogram(
                    x=df[df["is_outlier"]][feat], name="Outlier",
                    marker_color=BRAND_DANGER, opacity=0.8, nbinsx=40,
                ))
                fig.update_layout(
                    title=feat, barmode="overlay",
                    template="plotly_dark", height=250,
                    showlegend=False, margin=dict(l=30, r=10, t=40, b=30),
                )
                st.plotly_chart(fig, use_container_width=True)


# ── Tab: Outlier Explorer ────────────────────────────────────

def render_outlier_explorer(df: pd.DataFrame, feature_cols: list[str], threshold: float):
    st.subheader("Outlier Detail Explorer")

    outliers = df[df["anomaly_score"] >= threshold].sort_values("anomaly_score", ascending=False)
    st.markdown(f"**{len(outliers)}** readings exceed the threshold of **{threshold}**")

    if outliers.empty:
        st.success("No outliers above the selected threshold.")
        return

    # Scatter: pick two features
    col1, col2 = st.columns(2)
    with col1:
        x_feat = st.selectbox("X-axis feature", feature_cols, index=0)
    with col2:
        y_feat = st.selectbox("Y-axis feature", feature_cols, index=min(1, len(feature_cols) - 1))

    fig = px.scatter(
        df, x=x_feat, y=y_feat,
        color="anomaly_score",
        color_continuous_scale=["#2ecc71", "#f39c12", "#e74c3c"],
        symbol=df["is_outlier"].map({True: "x", False: "circle"}),
        opacity=0.6,
        hover_data=["timestamp", "device_id", "seq_id", "anomaly_score"],
        template="plotly_dark",
    )
    fig.update_layout(height=500, title=f"{x_feat} vs {y_feat} (colored by anomaly score)")
    st.plotly_chart(fig, use_container_width=True)

    # Parallel coordinates for outliers
    st.subheader("Outlier Parallel Coordinates")
    top_outliers = outliers.head(200)
    fig_par = px.parallel_coordinates(
        top_outliers,
        dimensions=feature_cols + ["anomaly_score"],
        color="anomaly_score",
        color_continuous_scale=["#f39c12", "#e74c3c"],
        template="plotly_dark",
    )
    fig_par.update_layout(height=450)
    st.plotly_chart(fig_par, use_container_width=True)

    # Data table
    st.subheader("Top Outliers Table")
    display_cols = ["timestamp", "device_id", "seq_id", "anomaly_score"] + feature_cols
    st.dataframe(
        outliers[display_cols].head(100).style.background_gradient(
            subset=["anomaly_score"], cmap="YlOrRd"
        ),
        use_container_width=True,
        height=400,
    )


# ── Tab: Per-Device Breakdown ────────────────────────────────

def render_device_breakdown(df: pd.DataFrame, feature_cols: list[str]):
    st.subheader("Per-Device Analysis")

    devices = df["device_id"].unique().tolist()
    if len(devices) == 0:
        st.info("No device data available.")
        return

    # Summary table
    summary = df.groupby("device_id").agg(
        samples=("anomaly_score", "count"),
        outliers=("is_outlier", "sum"),
        avg_score=("anomaly_score", "mean"),
        max_score=("anomaly_score", "max"),
        avg_temperature=("temperature_c", "mean"),
        avg_humidity=("humidity_pct", "mean"),
        avg_gas_pct=("gas_pct", "mean"),
    ).round(3).reset_index()
    summary["outlier_rate"] = (summary["outliers"] / summary["samples"]).round(4)

    st.dataframe(summary, use_container_width=True)

    # Per-device score over time
    selected_device = st.selectbox("Select device for detailed view", devices)
    dev_df = df[df["device_id"] == selected_device]

    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, vertical_spacing=0.08,
                        subplot_titles=["Anomaly Score Over Time", "Sensor Readings"])

    fig.add_trace(go.Scattergl(
        x=dev_df["timestamp"], y=dev_df["anomaly_score"],
        mode="lines+markers", name="Score",
        marker=dict(
            color=dev_df["is_outlier"].map({True: BRAND_DANGER, False: BRAND_PRIMARY}),
            size=4,
        ),
        line=dict(width=1, color=BRAND_WARNING),
    ), row=1, col=1)

    for feat in feature_cols[:4]:
        fig.add_trace(go.Scattergl(
            x=dev_df["timestamp"], y=dev_df[feat],
            mode="lines", name=feat, line=dict(width=1),
        ), row=2, col=1)

    fig.update_layout(
        height=600, template="plotly_dark",
        margin=dict(l=60, r=20, t=40, b=30),
    )
    st.plotly_chart(fig, use_container_width=True)


# ── Tab: Raw Data & Stats ────────────────────────────────────

def render_stats(df: pd.DataFrame, feature_cols: list[str], metadata: dict):
    st.subheader("Feature Statistics")

    stats = metadata.get("feature_stats", {})
    if stats:
        stats_df = pd.DataFrame(stats).T
        stats_df.index.name = "Feature"
        st.dataframe(stats_df.style.format("{:.4f}"), use_container_width=True)

    st.subheader("Score Statistics")
    score_stats = metadata.get("score_stats", {})
    if score_stats:
        st.json(score_stats)

    st.subheader("Raw Training Data (sample)")
    st.dataframe(df.head(500), use_container_width=True, height=400)

    # Download
    csv = df.to_csv(index=False)
    st.download_button(
        "📥 Download Full Training Data (CSV)",
        data=csv,
        file_name="reteq_training_data.csv",
        mime="text/csv",
    )


# ── Main App ─────────────────────────────────────────────────

def main():
    # Try to load
    artifacts = load_artifacts(DEFAULT_ARTIFACTS_DIR, _cache_buster=0)
    model = load_model(DEFAULT_MODEL_PATH, _cache_buster=0)

    metadata = artifacts["metadata"] if artifacts else None
    sidebar_config = render_sidebar(metadata)

    st.title("🔬 ReTeqFusion — AI Model Inspector")

    if artifacts is None:
        st.error(
            f"No training artifacts found at `{DEFAULT_ARTIFACTS_DIR}`.\n\n"
            "**To generate artifacts:**\n"
            "1. `curl -X POST http://localhost:8000/api/v1/ai/train`\n"
            "2. `docker cp reteq-server:/app/ai_models ./streamlit/ai_models`\n"
            "3. Reload this page."
        )
        return

    df            = artifacts["df"]
    feature_cols  = artifacts["feature_cols"]
    importances   = artifacts["feature_importances"]
    threshold     = sidebar_config["threshold"]

    # KPI row
    render_kpi_header(df, metadata)
    st.divider()

    # Tabs
    tabs = st.tabs([
        "📈 Time Series",
        "📊 Score Distribution",
        "🎯 Feature Importance",
        "🔍 Outlier Explorer",
        "📱 Device Breakdown",
        "📋 Data & Stats",
    ])

    with tabs[0]:
        render_timeseries(df, feature_cols, threshold)

    with tabs[1]:
        render_score_distribution(df, metadata, threshold)

    with tabs[2]:
        render_feature_importance(feature_cols, importances, df)

    with tabs[3]:
        render_outlier_explorer(df, feature_cols, threshold)

    with tabs[4]:
        render_device_breakdown(df, feature_cols)

    with tabs[5]:
        render_stats(df, feature_cols, metadata)


if __name__ == "__main__":
    main()
