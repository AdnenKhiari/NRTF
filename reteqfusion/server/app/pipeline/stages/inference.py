"""
AI Inference Stage — hooks into the real-time pipeline.

Currently a pass-through stub. The AI registry is queried here;
if a model is loaded and ready, it runs inference synchronously.

To activate:
  1. Train a model via the background training job.
  2. Register it in app/ai/registry.py.
  3. The next message through this stage will use it automatically.
"""
from __future__ import annotations

import logging

from app.pipeline.base import PipelineContext, Stage

log = logging.getLogger(__name__)


class InferenceStage(Stage):
    """
    Runs AI inference on each reading if a model is loaded.
    Populates ctx.reading.ai_anomaly_score.
    """

    async def process(self, ctx: PipelineContext) -> PipelineContext:
        if ctx.reading is None:
            return ctx

        from app.ai.registry import model_registry
        from app.metrics.prometheus import ai_model_ready

        model = model_registry.get("anomaly_detector")
        if model is None or not model.is_ready():
            ai_model_ready.labels(model_name="anomaly_detector").set(0)
            return ctx

        ai_model_ready.labels(model_name="anomaly_detector").set(1)

        try:
            features = _extract_features(ctx.reading)
            score = await model.predict(features)
            ctx.reading.ai_anomaly_score = float(score)

            # Promote anomaly_flag if AI score exceeds threshold
            if score is not None and score > model.threshold:
                ctx.reading.anomaly_flag = True
                log.info(
                    "AI anomaly detected",
                    extra={"device_id": ctx.device_id, "score": score},
                )
        except Exception as exc:
            log.warning(
                "AI inference error (skipping)",
                extra={"device_id": ctx.device_id, "error": str(exc)},
            )

        return ctx


def _extract_features(reading) -> list[float]:
    """Extract numeric features for the anomaly model.

    Returns NaN for missing values — the model's predict() imputes them with
    the training-set mean via the fitted StandardScaler, which is far more
    accurate than substituting zero (an arbitrary raw-scale value).

    Must match FEATURE_COLS in app.jobs.training (7-dimensional):
      temperature_c, humidity_pct, gas_voltage_v, gas_rs_ohms,
      gas_pct, voc_index, rssi_dbm
    """
    def _f(val) -> float:
        return float(val) if val is not None else float("nan")

    return [
        _f(reading.temperature_c),
        _f(reading.humidity_pct),
        _f(reading.gas_voltage_v),
        _f(reading.gas_rs_ohms),
        _f(reading.gas_pct),
        _f(reading.voc_index),
        _f(reading.rssi_dbm),
    ]
