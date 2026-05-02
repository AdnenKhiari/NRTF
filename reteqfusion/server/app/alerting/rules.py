"""
Alert rule definitions.
Each rule is a pure function: PipelineContext → AlertEvent | None.
New rules are added here — no other file needs to change.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from app.models.alert import AlertEvent, AlertSeverity, AlertType
from app.pipeline.base import PipelineContext


def rule_invalid_data(ctx: PipelineContext) -> Optional[AlertEvent]:
    if ctx.validation_errors:
        return AlertEvent(
            alert_type=AlertType.INVALID_DATA,
            severity=AlertSeverity.WARNING,
            device_id=ctx.device_id,
            message=f"{len(ctx.validation_errors)} field(s) out of physical range",
            data={"errors": ctx.validation_errors},
            created_at=datetime.now(timezone.utc),
        )
    return None


def rule_seq_gap(ctx: PipelineContext) -> Optional[AlertEvent]:
    if ctx.gap_description:
        return AlertEvent(
            alert_type=AlertType.SEQ_GAP,
            severity=AlertSeverity.WARNING,
            device_id=ctx.device_id,
            message=ctx.gap_description,
            data={"seq_id": ctx.reading.seq_id if ctx.reading else None},
            created_at=datetime.now(timezone.utc),
        )
    return None


def rule_device_anomaly(ctx: PipelineContext) -> Optional[AlertEvent]:
    if ctx.reading and ctx.reading.anomaly_flag:
        return AlertEvent(
            alert_type=AlertType.ANOMALY,
            severity=AlertSeverity.WARNING,
            device_id=ctx.device_id,
            message="Device-reported anomaly (Z-score threshold exceeded on-device)",
            data={
                "ai_anomaly_score": ctx.reading.ai_anomaly_score,
                "seq_id":           ctx.reading.seq_id,
            },
            created_at=datetime.now(timezone.utc),
        )
    return None


def rule_ai_anomaly(ctx: PipelineContext) -> Optional[AlertEvent]:
    if (
        ctx.reading
        and ctx.reading.ai_anomaly_score is not None
        and ctx.reading.ai_anomaly_score > 0.8  # configurable threshold
        and not ctx.reading.anomaly_flag         # avoid duplicate with above
    ):
        return AlertEvent(
            alert_type=AlertType.ANOMALY,
            severity=AlertSeverity.CRITICAL,
            device_id=ctx.device_id,
            message=f"Server-side AI anomaly (score={ctx.reading.ai_anomaly_score:.3f})",
            data={"ai_anomaly_score": ctx.reading.ai_anomaly_score},
            created_at=datetime.now(timezone.utc),
        )
    return None


# Ordered list of rules evaluated on every message
ALL_RULES = [
    rule_invalid_data,
    rule_seq_gap,
    rule_device_anomaly,
    rule_ai_anomaly,
]
