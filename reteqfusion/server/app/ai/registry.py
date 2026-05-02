"""
Model registry — single place to load, register, and serve AI models.
The inference pipeline stage and training jobs both use this registry.
"""
from __future__ import annotations

import logging
from typing import Optional

from app.ai.base import BaseModel

log = logging.getLogger(__name__)


class ModelRegistry:
    def __init__(self) -> None:
        self._models: dict[str, BaseModel] = {}

    def register(self, name: str, model: BaseModel) -> None:
        self._models[name] = model
        log.info(f"AI model registered: {name} (ready={model.is_ready()})")

    def get(self, name: str) -> Optional[BaseModel]:
        return self._models.get(name)

    def unregister(self, name: str) -> None:
        self._models.pop(name, None)

    def list_models(self) -> dict[str, bool]:
        """Returns {model_name: is_ready} for all registered models."""
        return {name: m.is_ready() for name, m in self._models.items()}


# Module-level singleton
model_registry = ModelRegistry()
