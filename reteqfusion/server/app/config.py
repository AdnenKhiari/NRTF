from __future__ import annotations

import os
from functools import lru_cache
from typing import Literal

from pydantic import Field, computed_field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    # ── App ───────────────────────────────────────────────────
    APP_NAME: str = "ReTeqFusion IoT Server"
    APP_VERSION: str = "1.0.0"
    APP_ENV: Literal["development", "staging", "production"] = "development"
    DEBUG: bool = False

    # ── MQTT (EMQX) ───────────────────────────────────────────
    MQTT_HOST: str = "emqx"
    MQTT_PORT: int = 8883
    MQTT_USER: str = "reteq-server"
    MQTT_PASS: str = "ServerPass@1"
    MQTT_TLS_CA: str = "/certs/ca.crt"
    MQTT_CLIENT_ID: str = "reteq-server-001"
    MQTT_TOPIC_DATA: str = "iot/reteq/+/data"
    MQTT_TOPIC_STATUS: str = "iot/reteq/+/status"
    MQTT_KEEPALIVE: int = 60
    # Reconnection: exponential backoff — max 60s
    MQTT_RECONNECT_BASE_DELAY: float = 1.0
    MQTT_RECONNECT_MAX_DELAY: float = 60.0

    # ── TimescaleDB (PostgreSQL) ───────────────────────────────
    DB_HOST: str = "timescaledb"
    DB_PORT: int = 5432
    DB_NAME: str = "reteq"
    DB_USER: str = "reteq"
    DB_PASS: str = "reteqpass"
    DB_POOL_SIZE: int = 20
    DB_POOL_MAX_OVERFLOW: int = 10

    @computed_field
    @property
    def db_url(self) -> str:
        return (
            f"postgresql+asyncpg://{self.DB_USER}:{self.DB_PASS}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )

    @computed_field
    @property
    def db_url_sync(self) -> str:
        return (
            f"postgresql+psycopg2://{self.DB_USER}:{self.DB_PASS}"
            f"@{self.DB_HOST}:{self.DB_PORT}/{self.DB_NAME}"
        )

    # ── Alerting ──────────────────────────────────────────────
    ALERT_WEBHOOK_URL: str | None = None
    ALERT_WEBHOOK_TIMEOUT: float = 5.0
    ALERT_DEVICE_OFFLINE_AFTER_SECONDS: int = 5          # WARNING after 5 s
    ALERT_DEVICE_OFFLINE_CRITICAL_AFTER_SECONDS: int = 30  # CRITICAL after 30 s

    # ── AI / ML ───────────────────────────────────────────────
    AI_MODELS_DIR: str = "/app/ai_models"
    AI_ANOMALY_ENABLED: bool = True
    AI_IMPUTER_ENABLED: bool = False

    # ── Background Jobs ───────────────────────────────────────
    KPI_JOB_INTERVAL_SECONDS: int = 30
    UPTIME_CHECK_INTERVAL_SECONDS: int = 30
    TRAINING_JOB_INTERVAL_HOURS: int = 24
    ANALYSIS_JOB_INTERVAL_HOURS: int = 6

    # ── Prometheus ────────────────────────────────────────────
    PROMETHEUS_ENABLED: bool = True

    # ── SSE Stream ────────────────────────────────────────────
    SSE_QUEUE_MAX_SIZE: int = 100   # per subscriber
    SSE_HEARTBEAT_INTERVAL: float = 30.0


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings: Settings = get_settings()
