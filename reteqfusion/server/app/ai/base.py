"""
AI/ML abstraction layer.
All models implement BaseModel. All trainers implement BaseTrainer.
This interface is stable — adding new models doesn't change the pipeline.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

import numpy as np


class BaseModel(ABC):
    """Abstract inference model."""

    threshold: float = 0.5  # override per model

    @abstractmethod
    async def predict(self, features: list[float]) -> float:
        """Return anomaly score in [0, 1]. Higher = more anomalous."""
        ...

    @abstractmethod
    def is_ready(self) -> bool:
        """True when model is trained/loaded and ready for inference."""
        ...

    @abstractmethod
    def load(self, path: str) -> None:
        """Load a serialized model from disk."""
        ...

    @abstractmethod
    def save(self, path: str) -> None:
        """Serialize model to disk for persistence."""
        ...


class BaseTrainer(ABC):
    """Abstract model trainer. Runs as a background job."""

    @abstractmethod
    async def train(self, data: np.ndarray) -> BaseModel:
        """Train on historical data and return a ready model."""
        ...

    @property
    def model_name(self) -> str:
        return self.__class__.__name__.replace("Trainer", "").lower()
