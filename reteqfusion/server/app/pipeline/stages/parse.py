from __future__ import annotations

import json
import logging

from app.pipeline.base import PipelineContext, Stage

log = logging.getLogger(__name__)


class ParseStage(Stage):
    """
    Parses raw MQTT payload bytes → dict → SensorReading (Pydantic).
    On failure: marks should_persist=False and returns early.
    """

    async def process(self, ctx: PipelineContext) -> PipelineContext:
        from app.models.reading import SensorReading

        raw = ctx.raw_payload

        # Payload arrives as dict (already decoded by dispatcher) or bytes
        if isinstance(raw, (bytes, bytearray)):
            try:
                raw = json.loads(raw.decode("utf-8"))
            except (json.JSONDecodeError, UnicodeDecodeError) as exc:
                log.error("JSON parse failure", extra={"error": str(exc)})
                ctx.should_persist = False
                ctx.should_alert = False
                return ctx

        # Validate schema with Pydantic — unknown fields are ignored
        try:
            ctx.reading = SensorReading.model_validate(raw)
            ctx.device_id = ctx.reading.device_id
        except Exception as exc:
            log.error(
                "Schema validation failure",
                extra={"error": str(exc), "payload_keys": list(raw.keys())},
            )
            ctx.should_persist = False
            return ctx

        return ctx
