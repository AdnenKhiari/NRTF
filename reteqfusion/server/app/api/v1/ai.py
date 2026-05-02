"""
AI model management endpoints.

POST /ai/train   — trigger training in-process (model auto-reloads)
POST /ai/reload  — hot-reload model from disk (no restart needed)
GET  /ai/status  — current model registry state
"""
from __future__ import annotations

import asyncio
import logging
import os

from fastapi import APIRouter, BackgroundTasks

from app.config import settings

log = logging.getLogger(__name__)

router = APIRouter(prefix="/ai", tags=["ai"])


@router.get("/status")
async def model_status():
    """Return readiness state of all registered AI models."""
    from app.ai.registry import model_registry

    models = model_registry.list_models()
    return {
        "models": {name: {"ready": ready} for name, ready in models.items()},
        "model_path": f"{settings.AI_MODELS_DIR}/anomaly_detector.pkl",
        "model_on_disk": os.path.exists(f"{settings.AI_MODELS_DIR}/anomaly_detector.pkl"),
    }


@router.post("/train", status_code=202)
async def trigger_training(background_tasks: BackgroundTasks):
    """
    Trigger AI model training as a background task inside the running server.
    The trained model is automatically registered in the model registry —
    no restart required.
    """
    background_tasks.add_task(_run_training)
    return {"status": "training_started", "message": "Training job queued — model will auto-reload when complete."}


@router.post("/reload", status_code=200)
async def reload_model():
    """
    Hot-reload the anomaly detector model from disk.
    Use this after externally updating the .pkl file.
    """
    from app.ai.models.anomaly import IsolationForestModel
    from app.ai.registry import model_registry

    model_path = f"{settings.AI_MODELS_DIR}/anomaly_detector.pkl"
    if not os.path.exists(model_path):
        return {"status": "error", "message": "No model file found on disk."}

    model = IsolationForestModel()
    model.load(model_path)
    model_registry.register("anomaly_detector", model)

    return {"status": "reloaded", "message": "Model hot-reloaded from disk.", "ready": model.is_ready()}


async def _run_training():
    """Wrapper that runs the training job and logs outcome."""
    try:
        from app.jobs.training import run_training_job
        await run_training_job()
        log.info("Manual training trigger completed successfully.")
    except Exception as exc:
        log.exception("Manual training trigger failed: %s", exc)
