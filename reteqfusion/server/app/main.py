"""
ReTeqFusion IoT Server — FastAPI entry point.
Lifespan: initializes DB, starts MQTT client (Flow 2), registers background jobs,
wires alerting + SSE hooks into the pipeline orchestrator.
"""
from __future__ import annotations

import asyncio
import logging
import os
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.config import settings

logging.basicConfig(
    level=logging.DEBUG if settings.DEBUG else logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s — %(message)s",
)
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    # ── Startup ───────────────────────────────────────────────
    log.info("Starting %s v%s [%s]", settings.APP_NAME, settings.APP_VERSION, settings.APP_ENV)

    # 1. Verify DB connectivity
    from app.db.engine import init_db, close_db
    await init_db()

    # 2. Register alerting backends
    _register_alert_backends()

    # 3. Wire post-pipeline hooks: alerting + SSE broadcast
    from app.pipeline.orchestrator import register_hook
    from app.alerting.dispatcher import dispatch_alerts
    register_hook(dispatch_alerts)
    register_hook(_sse_broadcast_hook)

    # 4. Try to load persisted AI models from disk
    _try_load_ai_models()

    # 5. Start MQTT client (Flow 2) as a background asyncio task
    from app.mqtt.client import MQTTClient
    mqtt_client = MQTTClient()
    mqtt_task = asyncio.create_task(mqtt_client.start(), name="mqtt-client")

    # 6. Register and start background jobs
    from app.jobs.scheduler import scheduler, register_jobs
    register_jobs()
    scheduler.start()

    log.info("Server ready. Listening for IoT data.")

    yield  # ── Running ────────────────────────────────────────

    # ── Shutdown ──────────────────────────────────────────────
    log.info("Shutting down...")
    scheduler.shutdown(wait=False)

    mqtt_task.cancel()
    try:
        await asyncio.wait_for(mqtt_task, timeout=5.0)
    except (asyncio.CancelledError, asyncio.TimeoutError):
        pass

    await close_db()
    log.info("Shutdown complete.")


def create_app() -> FastAPI:
    app = FastAPI(
        title=settings.APP_NAME,
        version=settings.APP_VERSION,
        description=(
            "ReTeqFusion IoT Server — real-time sensor data ingestion, "
            "validation, alerting, AI inference, and REST API.\n\n"
            "**Dual-flow architecture:**\n"
            "- Flow 1: EMQX Rule Engine → TimescaleDB (raw data, always-on)\n"
            "- Flow 2: EMQX → FastAPI MQTT subscriber → pipeline → processed_readings\n\n"
            "Part 1 of the ReTeqFusion hackathon system."
        ),
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
        lifespan=lifespan,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Prometheus instrumentation + /metrics endpoint
    from app.metrics.prometheus import setup_prometheus
    setup_prometheus(app)

    # API routes (versioned)
    from app.api.v1.router import api_router
    app.include_router(api_router, prefix="/api/v1")

    return app


# ── Helpers ───────────────────────────────────────────────────

def _register_alert_backends() -> None:
    from app.alerting.dispatcher import register_backend
    from app.alerting.backends.structured_log import StructuredLogBackend

    register_backend(StructuredLogBackend())

    if settings.ALERT_WEBHOOK_URL:
        from app.alerting.backends.webhook import WebhookBackend
        register_backend(WebhookBackend(settings.ALERT_WEBHOOK_URL))
        log.info("Webhook alert backend registered", extra={"url": settings.ALERT_WEBHOOK_URL})


async def _sse_broadcast_hook(ctx) -> None:
    """Post-pipeline hook: broadcast processed reading to all SSE subscribers."""
    if ctx.reading is None:
        return

    from app.api.v1.stream import broadcaster
    from app.metrics.prometheus import sse_active_subscribers

    sse_active_subscribers.set(broadcaster.subscriber_count)

    data = ctx.reading.model_dump(mode="json")
    await broadcaster.publish(data)


def _try_load_ai_models() -> None:
    """Load persisted models from disk on startup if they exist."""
    from app.ai.registry import model_registry
    from app.ai.models.anomaly import IsolationForestModel

    model_path = f"{settings.AI_MODELS_DIR}/anomaly_detector.pkl"
    if os.path.exists(model_path):
        model = IsolationForestModel()
        try:
            model.load(model_path)
            model_registry.register("anomaly_detector", model)
            log.info("Loaded persisted anomaly detector model.")
        except Exception as exc:
            log.warning(f"Could not load anomaly model: {exc}")
    else:
        log.info("No persisted AI model found — will train after sufficient data is collected.")

    # RollingMeanImputer doesn't need loading — it warms up online
    if settings.AI_IMPUTER_ENABLED:
        from app.ai.models.imputer import RollingMeanImputer
        model_registry.register("imputer", RollingMeanImputer())


app = create_app()
