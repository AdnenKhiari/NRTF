"""
Missing value imputer — fills None sensor fields with model-predicted values.

Status: STUB — interface only. Activate after collecting sufficient history.
Strategy options: KNN, linear interpolation, or a simple rolling mean.
"""
from __future__ import annotations

import logging
from typing import Optional

import numpy as np

from app.ai.base import BaseModel, BaseTrainer
from app.models.reading import SensorReading

log = logging.getLogger(__name__)

IMPUTABLE_FIELDS = [
    "temperature_c", "humidity_pct",
    "gas_voltage_v", "gas_rs_ohms", "gas_pct", "voc_index",
]


class RollingMeanImputer(BaseModel):
    """
    Simple online imputer using a per-field rolling mean.
    No training required — warm-up takes ~N messages.
    """

    def __init__(self, window: int = 60) -> None:
        self._window = window
        self._buffers: dict[str, list[float]] = {f: [] for f in IMPUTABLE_FIELDS}
        self._ready = False

    def is_ready(self) -> bool:
        return self._ready

    def update(self, reading: SensorReading) -> None:
        """Feed a new reading into the rolling buffers."""
        any_value = False
        for field in IMPUTABLE_FIELDS:
            val = getattr(reading, field, None)
            if val is not None:
                buf = self._buffers[field]
                buf.append(val)
                if len(buf) > self._window:
                    buf.pop(0)
                any_value = True

        if any_value and not self._ready:
            filled = sum(1 for buf in self._buffers.values() if len(buf) > 0)
            if filled >= len(IMPUTABLE_FIELDS) // 2:
                self._ready = True

    async def predict(self, features: list[float]) -> float:
        # Imputer doesn't produce an anomaly score — use BaseModel interface for compatibility
        return 0.0

    def impute(self, reading: SensorReading) -> SensorReading:
        """Fill None fields with rolling mean estimates."""
        if not self._ready:
            return reading

        updates: dict = {}
        for field in IMPUTABLE_FIELDS:
            if getattr(reading, field, None) is None:
                buf = self._buffers[field]
                if buf:
                    updates[field] = float(np.mean(buf))

        if updates:
            reading = reading.model_copy(update=updates)
            log.debug(
                "Imputed missing values",
                extra={"device_id": reading.device_id, "fields": list(updates.keys())},
            )

        return reading

    def load(self, path: str) -> None:
        pass  # rolling mean is stateful — no serialization needed

    def save(self, path: str) -> None:
        pass

    async def train(self, data: np.ndarray):
        return self
