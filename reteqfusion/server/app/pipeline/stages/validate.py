from __future__ import annotations

import logging

from app.pipeline.base import PipelineContext, Stage
from app.core.validator import validate_reading

log = logging.getLogger(__name__)


class ValidateStage(Stage):
    """
    Applies physical range validation to all numeric sensor fields.
    Out-of-range values become None. Message is never dropped.
    Appends error strings to ctx.validation_errors for observability.
    """

    async def process(self, ctx: PipelineContext) -> PipelineContext:
        if ctx.reading is None:
            return ctx

        reading_dict = ctx.reading.model_dump()
        cleaned, errors = validate_reading(reading_dict)
        ctx.validation_errors.extend(errors)

        # Re-build reading with nullified out-of-range fields
        ctx.reading = ctx.reading.model_copy(
            update={
                k: cleaned[k]
                for k in cleaned
                if k in ctx.reading.model_fields
            }
        )
        ctx.reading.validation_errors = ctx.validation_errors

        if errors:
            log.info(
                "Validation errors in reading",
                extra={"device_id": ctx.device_id, "count": len(errors)},
            )

        return ctx
