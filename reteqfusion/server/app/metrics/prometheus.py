"""
Prometheus custom metrics for the ReTeqFusion IoT server.
Auto HTTP instrumentation is handled by prometheus-fastapi-instrumentator in main.py.
"""
from __future__ import annotations

from fastapi import FastAPI
from prometheus_client import Counter, Gauge, Histogram, Summary
from prometheus_fastapi_instrumentator import Instrumentator

# ── MQTT Metrics ──────────────────────────────────────────────
mqtt_messages_received = Counter(
    "reteq_mqtt_messages_received_total",
    "Total MQTT messages received by topic",
)

mqtt_reconnects_total = Counter(
    "reteq_mqtt_reconnects_total",
    "Total MQTT reconnection attempts",
)

mqtt_connected = Gauge(
    "reteq_mqtt_connected",
    "1 if MQTT client is currently connected to EMQX, 0 otherwise",
)

# ── Pipeline Metrics ──────────────────────────────────────────
pipeline_messages_total = Counter(
    "reteq_pipeline_messages_total",
    "Total messages processed through the pipeline",
)

pipeline_errors_total = Counter(
    "reteq_pipeline_errors_total",
    "Total pipeline stage errors",
    labelnames=["stage"],
)

pipeline_stage_duration = Histogram(
    "reteq_pipeline_stage_duration_seconds",
    "Duration of each pipeline stage",
    labelnames=["stage"],
    buckets=[0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.5, 1.0],
)

# ── Validation Metrics ────────────────────────────────────────
validation_failures_total = Counter(
    "reteq_validation_failures_total",
    "Total field-level physical range validation failures",
    labelnames=["device_id", "field"],
)

# ── Device Metrics ────────────────────────────────────────────
active_devices = Gauge(
    "reteq_active_devices",
    "Number of devices that sent data in the last 5 minutes",
)

device_latency = Histogram(
    "reteq_device_latency_milliseconds",
    "Latency between device timestamp and server ingestion",
    labelnames=["device_id"],
    buckets=[50, 100, 250, 500, 1000, 2500, 5000, 10000],
)

seq_id_gaps_total = Counter(
    "reteq_seq_id_gaps_total",
    "Total seq_id gaps detected per device",
    labelnames=["device_id"],
)

# ── Alert Metrics ─────────────────────────────────────────────
alerts_fired_total = Counter(
    "reteq_alerts_fired_total",
    "Total alerts fired",
    labelnames=["alert_type", "severity"],
)

# ── Background Job Metrics ────────────────────────────────────
uptime_check_runs_total = Counter(
    "reteq_uptime_check_runs_total",
    "Total uptime check job runs",
)

kpi_job_runs_total = Counter(
    "reteq_kpi_job_runs_total",
    "Total KPI aggregation job runs",
)

# ── AI Model Metrics ───────────────────────────────────────────
ai_model_training_total = Counter(
    "reteq_ai_model_training_total",
    "Total number of AI model training runs completed",
)

ai_model_last_trained_timestamp = Gauge(
    "reteq_ai_model_last_trained_timestamp",
    "Unix timestamp of the last successful AI model training",
)

ai_model_ready = Gauge(
    "reteq_ai_model_ready",
    "1 if the AI anomaly model is loaded and ready for inference, 0 otherwise",
    labelnames=["model_name"],
)

# ── SSE Metrics ───────────────────────────────────────────────
sse_active_subscribers = Gauge(
    "reteq_sse_active_subscribers",
    "Number of active SSE stream subscribers",
)


def setup_prometheus(app: FastAPI) -> None:
    """Attach prometheus-fastapi-instrumentator to the FastAPI app."""
    Instrumentator(
        should_group_status_codes=True,
        should_ignore_untemplated=True,
        excluded_handlers=["/metrics"],
    ).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)
