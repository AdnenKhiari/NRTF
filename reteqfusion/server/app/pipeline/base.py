"""
Pipeline stage abstraction.
Each stage receives a PipelineContext, mutates it, and returns it.
Stages are composable and independently testable.
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any, Optional

from app.models.reading import SensorReading


@dataclass
class PipelineContext:
    """Mutable context object passed through every stage."""

    # ── Input ─────────────────────────────────────────────────
    raw_payload: dict[str, Any]         # original MQTT JSON, never modified

    # ── Populated by stages ───────────────────────────────────
    reading: Optional[SensorReading] = None
    device_id: str = ""
    validation_errors: list[str] = field(default_factory=list)
    gap_description: Optional[str] = None

    # ── Flow control ──────────────────────────────────────────
    should_persist: bool = True         # set False to skip DB write (e.g. parse failure)
    should_alert: bool = True

    # ── Side-channel metadata ─────────────────────────────────
    metadata: dict[str, Any] = field(default_factory=dict)


class Stage(ABC):
    """Abstract pipeline stage."""

    @abstractmethod
    async def process(self, ctx: PipelineContext) -> PipelineContext:
        ...

    @property
    def name(self) -> str:
        return self.__class__.__name__
