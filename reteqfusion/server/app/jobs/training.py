"""
AI model training job — runs every N hours.
Loads recent processed data, trains IsolationForest, registers in model registry.
Exports training artifacts (data, scores, metadata) for the Streamlit dashboard.

Requires at least MIN_TRAINING_SAMPLES records to proceed.
"""
from __future__ import annotations

import json as _json
import logging
import os
import time as _time

import numpy as np

from app.config import settings

log = logging.getLogger(__name__)

MIN_TRAINING_SAMPLES = 500
FEATURE_COLS = [
    "temperature_c", "humidity_pct",
    "gas_voltage_v", "gas_rs_ohms", "gas_pct", "voc_index",
    "rssi_dbm",
]
# Extra columns fetched for artifact export (not used as model features)
META_COLS = ["device_id", "ts", "seq_id", "anomaly_flag", "ai_anomaly_score"]

ARTIFACTS_DIR = f"{settings.AI_MODELS_DIR}/artifacts"


async def run_training_job() -> None:
    log.info("AI training job: fetching training data...")

    data, meta = await _fetch_training_data()
    if data is None or len(data) < MIN_TRAINING_SAMPLES:
        log.info(
            "Insufficient training data — skipping",
            extra={"available": len(data) if data is not None else 0, "required": MIN_TRAINING_SAMPLES},
        )
        return

    log.info(f"Training IsolationForest on {len(data)} samples...")

    from app.ai.models.anomaly import IsolationForestTrainer
    from app.ai.registry import model_registry

    trainer = IsolationForestTrainer(contamination=0.01, n_estimators=200)
    model = await trainer.train(data)

    # Save to disk for persistence across restarts
    model_path = f"{settings.AI_MODELS_DIR}/anomaly_detector.pkl"
    try:
        model.save(model_path)
    except Exception as exc:
        log.warning(f"Could not save model to disk: {exc}")

    # ── Export artifacts for Streamlit dashboard ──────────────
    try:
        _export_artifacts(model, data, meta, trainer)
    except Exception as exc:
        log.warning(f"Could not export training artifacts: {exc}")

    model_registry.register("anomaly_detector", model)

    from app.metrics.prometheus import ai_model_training_total, ai_model_last_trained_timestamp
    ai_model_training_total.inc()
    ai_model_last_trained_timestamp.set(_time.time())

    log.info("IsolationForest training complete and model registered.")


def _export_artifacts(model, data: np.ndarray, meta: list[dict], trainer) -> None:
    """
    Write all artifacts the Streamlit dashboard needs:
      - training_data.npz      (features + metadata arrays)
      - training_scores.npz    (anomaly scores, labels, decision function)
      - training_metadata.json (timestamp, params, column names, stats)
    """
    import pickle

    os.makedirs(ARTIFACTS_DIR, exist_ok=True)
    clf = model._model      # sklearn IsolationForest (fitted on scaled data)
    scaler = model._scaler  # sklearn StandardScaler

    # ── Scale raw training data before scoring (must match training) ─────
    X_scaled = scaler.transform(data)

    # ── Compute scores on training data ──────────────────────
    raw_scores  = clf.score_samples(X_scaled)    # negative, lower = more anomalous
    decision    = clf.decision_function(X_scaled) # shifted; >0 inlier, <0 outlier
    labels      = clf.predict(X_scaled)           # 1 = inlier, -1 = outlier
    spread = model._score_high - model._score_low or 1.0
    norm_scores = np.clip(
        (model._score_high - decision) / spread, 0.0, 1.0
    )  # higher = more anomalous, calibrated to p95/p02 of training distribution

    # ── Feature importance via mean path-length drop ─────────
    feature_importances = _compute_feature_importance(clf, data)

    # ── Per-feature statistics ───────────────────────────────
    feature_stats = {}
    for i, col in enumerate(FEATURE_COLS):
        vals = data[:, i]
        feature_stats[col] = {
            "mean": float(np.mean(vals)),
            "std":  float(np.std(vals)),
            "min":  float(np.min(vals)),
            "max":  float(np.max(vals)),
            "median": float(np.median(vals)),
            "null_rate": float(np.sum(vals == 0.0) / len(vals)),  # 0.0 = was null
        }

    # ── Save arrays ──────────────────────────────────────────
    # Metadata arrays (timestamps, device_ids)
    timestamps  = np.array([m["ts"] for m in meta], dtype="U30")
    device_ids  = np.array([m["device_id"] for m in meta], dtype="U50")
    seq_ids     = np.array([m.get("seq_id", 0) or 0 for m in meta], dtype=np.int64)
    device_flags = np.array([m.get("anomaly_flag", False) for m in meta], dtype=bool)

    np.savez_compressed(
        f"{ARTIFACTS_DIR}/training_data.npz",
        features=data,
        timestamps=timestamps,
        device_ids=device_ids,
        seq_ids=seq_ids,
        device_anomaly_flags=device_flags,
    )

    np.savez_compressed(
        f"{ARTIFACTS_DIR}/training_scores.npz",
        raw_scores=raw_scores,
        norm_scores=norm_scores,
        decision_function=decision,
        labels=labels,
        feature_importances=feature_importances,
    )

    # ── Save JSON metadata ───────────────────────────────────
    n_outliers = int(np.sum(labels == -1))
    metadata = {
        "trained_at":          _time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
        "trained_at_unix":     _time.time(),
        "n_samples":           len(data),
        "n_features":          len(FEATURE_COLS),
        "n_outliers":          n_outliers,
        "n_inliers":           len(data) - n_outliers,
        "outlier_fraction":    round(n_outliers / len(data), 4) if len(data) > 0 else 0,
        "contamination":       trainer.contamination,
        "n_estimators":        trainer.n_estimators,
        "threshold":           model.threshold,
        "feature_columns":     FEATURE_COLS,
        "feature_importances": {col: round(float(v), 4) for col, v in zip(FEATURE_COLS, feature_importances)},
        "feature_stats":       feature_stats,
        "score_stats": {
            "mean":   round(float(np.mean(norm_scores)), 4),
            "std":    round(float(np.std(norm_scores)), 4),
            "min":    round(float(np.min(norm_scores)), 4),
            "max":    round(float(np.max(norm_scores)), 4),
            "median": round(float(np.median(norm_scores)), 4),
            "p95":    round(float(np.percentile(norm_scores, 95)), 4),
            "p99":    round(float(np.percentile(norm_scores, 99)), 4),
        },
        "unique_devices":      list(set(m["device_id"] for m in meta)),
        "time_range": {
            "start": str(timestamps[-1]) if len(timestamps) > 0 else None,
            "end":   str(timestamps[0]) if len(timestamps) > 0 else None,
        },
        "model_path":    f"{settings.AI_MODELS_DIR}/anomaly_detector.pkl",
        "artifacts_dir": ARTIFACTS_DIR,
    }

    with open(f"{ARTIFACTS_DIR}/training_metadata.json", "w") as f:
        _json.dump(metadata, f, indent=2)

    log.info(
        "Training artifacts exported",
        extra={"dir": ARTIFACTS_DIR, "n_outliers": n_outliers, "n_samples": len(data)},
    )


def _compute_feature_importance(clf, data: np.ndarray) -> np.ndarray:
    """
    Estimate feature importance by measuring how much each feature
    contributes to anomaly scoring via permutation importance.
    """
    baseline = clf.score_samples(data).mean()
    importances = np.zeros(data.shape[1])

    rng = np.random.RandomState(42)
    for i in range(data.shape[1]):
        data_perm = data.copy()
        data_perm[:, i] = rng.permutation(data_perm[:, i])
        perm_score = clf.score_samples(data_perm).mean()
        importances[i] = abs(baseline - perm_score)

    # Normalize to sum to 1
    total = importances.sum()
    if total > 0:
        importances = importances / total

    return importances


async def _fetch_training_data() -> tuple[np.ndarray | None, list[dict]]:
    from app.db.engine import AsyncSessionFactory
    from sqlalchemy import text

    all_cols = META_COLS + FEATURE_COLS

    async with AsyncSessionFactory() as db:
        result = await db.execute(
            text(f"""
                SELECT {', '.join(all_cols)}
                FROM processed_readings
                WHERE ts > NOW() - INTERVAL '7 days'
                  AND temperature_c IS NOT NULL
                ORDER BY ts DESC
                LIMIT 50000
            """)
        )
        rows = result.fetchall()

    if not rows:
        return None, []

    # Split meta and feature columns
    n_meta = len(META_COLS)
    meta = []
    for row in rows:
        meta.append({
            "device_id":        str(row[0]),
            "ts":               str(row[1]),
            "seq_id":           row[2],
            "anomaly_flag":     row[3],
            "ai_anomaly_score": row[4],
        })

    raw = np.array([
        [float(v) if v is not None else float("nan") for v in row[n_meta:]]
        for row in rows
    ])

    col_means = np.nanmean(raw, axis=0)
    col_means = np.where(np.isnan(col_means), 0.0, col_means)

    nan_mask = np.isnan(raw)
    if nan_mask.any():
        raw[nan_mask] = np.take(col_means, np.where(nan_mask)[1])

    return raw, meta
