"""
Pipeline orchestrator — chains stages and feeds outputs to alerting and SSE.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Awaitable

from app.pipeline.base import PipelineContext, Stage
from app.pipeline.stages.parse import ParseStage
from app.pipeline.stages.validate import ValidateStage
from app.pipeline.stages.enrich import EnrichStage
from app.pipeline.stages.inference import InferenceStage
from app.pipeline.stages.persist import PersistStage

log = logging.getLogger(__name__)

# Hooks registered at startup — alerting and SSE broadcast attach here
_post_pipeline_hooks: list[Callable[[PipelineContext], Awaitable[None]]] = []


def register_hook(fn: Callable[[PipelineContext], Awaitable[None]]) -> None:
    """Register a post-pipeline callback (alerting dispatcher, SSE broadcaster)."""
    _post_pipeline_hooks.append(fn)


class Pipeline:
    """
    Ordered chain of stages.
    Stages are executed sequentially; any stage can set ctx.should_persist=False
    to short-circuit DB writes without stopping later stages (e.g. alerting still fires).
    """

    def __init__(self) -> None:
        self._stages: list[Stage] = [
            ParseStage(),
            ValidateStage(),
            EnrichStage(),
            InferenceStage(),
            PersistStage(),
        ]

    async def run(self, raw_payload: dict) -> PipelineContext:
        from app.metrics.prometheus import (
            pipeline_messages_total,
            pipeline_stage_duration,
            pipeline_errors_total,
        )

        ctx = PipelineContext(raw_payload=raw_payload)

        for stage in self._stages:
            t0 = time.perf_counter()
            try:
                ctx = await stage.process(ctx)
            except Exception as exc:
                log.exception(
                    "Stage error",
                    extra={"stage": stage.name, "error": str(exc)},
                )
                pipeline_errors_total.labels(stage=stage.name).inc()
            finally:
                elapsed = time.perf_counter() - t0
                pipeline_stage_duration.labels(stage=stage.name).observe(elapsed)

        pipeline_messages_total.inc()

        # Fire post-pipeline hooks (alerting + SSE) regardless of persist outcome
        for hook in _post_pipeline_hooks:
            try:
                await hook(ctx)
            except Exception as exc:
                log.warning("Post-pipeline hook error", extra={"error": str(exc)})

        return ctx


# Module-level singleton
pipeline = Pipeline()
