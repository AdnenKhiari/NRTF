"""
Isolation Forest anomaly detector with StandardScaler preprocessing.

Features used (7-dimensional):
  temperature_c, humidity_pct, gas_voltage_v, gas_rs_ohms,
  gas_pct, voc_index, rssi_dbm

Design:
  - All features are z-score normalised before training and inference so that
    high-magnitude columns (e.g. gas_rs_ohms in kΩ) do not dominate.
  - contamination=0.01 → model only expects 1 % of data to be anomalous.
  - The anomaly score is mapped to [0, 1] using the p95/p02 percentiles of the
    decision_function evaluated on the training set:
        score = clip((p95 - decision) / (p95 - p02), 0, 1)
    so a score > 0.85 means the reading is more extreme than ~98 % of the
    training distribution — a genuine, large anomaly.
  - Scaler means are used for NaN imputation at inference time.
"""
from __future__ import annotations

import asyncio
import logging
import os
import pickle

import numpy as np

from app.ai.base import BaseModel, BaseTrainer

log = logging.getLogger(__name__)


class IsolationForestModel(BaseModel):
    # Score threshold above which a reading is flagged.
    # 0.85 ≈ bottom 1-2 % of the training decision-function distribution.
    threshold: float = 0.85

    def __init__(self) -> None:
        self._model = None    # sklearn IsolationForest (fitted on scaled data)
        self._scaler = None   # sklearn StandardScaler (fit on training features)
        # Calibration anchors from training decision_function scores:
        self._score_high: float = 0.15   # p95  — typical inlier  → normalised score ≈ 0
        self._score_low: float  = -0.15  # p02  — extreme outlier → normalised score ≈ 1

    def is_ready(self) -> bool:
        return self._model is not None and self._scaler is not None

    async def predict(self, features: list[float]) -> float:
        if not self.is_ready():
            return 0.0

        loop = asyncio.get_event_loop()
        X = np.array(features, dtype=float).reshape(1, -1)

        def _score() -> float:
            # Impute NaN with each feature's training mean (= 0 in scaled space)
            X_clean = np.where(np.isnan(X), self._scaler.mean_, X)
            X_scaled = self._scaler.transform(X_clean)
            decision = self._model.decision_function(X_scaled)[0]
            spread = self._score_high - self._score_low or 1.0
            score = (self._score_high - decision) / spread
            return float(np.clip(score, 0.0, 1.0))

        return await loop.run_in_executor(None, _score)

    def load(self, path: str) -> None:
        with open(path, "rb") as f:
            saved = pickle.load(f)
        self._model      = saved["model"]
        self._scaler     = saved["scaler"]
        self._score_high = saved.get("score_high", 0.15)
        self._score_low  = saved.get("score_low", -0.15)
        self.threshold   = saved.get("threshold", 0.85)
        log.info(f"IsolationForest model loaded from {path}")

    def save(self, path: str) -> None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        payload = {
            "model":      self._model,
            "scaler":     self._scaler,
            "score_high": self._score_high,
            "score_low":  self._score_low,
            "threshold":  self.threshold,
        }
        with open(path, "wb") as f:
            pickle.dump(payload, f)
        log.info(f"IsolationForest model saved to {path}")


class IsolationForestTrainer(BaseTrainer):
    def __init__(self, contamination: float = 0.01, n_estimators: int = 200) -> None:
        self.contamination = contamination
        self.n_estimators = n_estimators

    async def train(self, data: np.ndarray) -> IsolationForestModel:
        from sklearn.ensemble import IsolationForest
        from sklearn.preprocessing import StandardScaler

        loop = asyncio.get_event_loop()

        def _fit():
            # Z-score normalise so all features contribute equally
            scaler = StandardScaler()
            X_scaled = scaler.fit_transform(data)

            clf = IsolationForest(
                contamination=self.contamination,
                n_estimators=self.n_estimators,
                max_features=1.0,
                bootstrap=False,
                random_state=42,
            )
            clf.fit(X_scaled)

            # Calibrate score normalisation from the training distribution
            decisions = clf.decision_function(X_scaled)
            score_high = float(np.percentile(decisions, 95))  # typical inlier
            score_low  = float(np.percentile(decisions, 2))   # extreme outlier

            return clf, scaler, score_high, score_low

        clf, scaler, score_high, score_low = await loop.run_in_executor(None, _fit)

        model = IsolationForestModel()
        model._model      = clf
        model._scaler     = scaler
        model._score_high = score_high
        model._score_low  = score_low
        model.threshold   = 0.85  # flag only if score > 85th pct of training anomalousness

        log.info(
            f"IsolationForest trained on {len(data)} samples — "
            f"contamination={self.contamination}, "
            f"score_high={score_high:.4f}, score_low={score_low:.4f}"
        )
        return model
