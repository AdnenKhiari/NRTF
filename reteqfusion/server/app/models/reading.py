from __future__ import annotations

from datetime import datetime
from typing import Optional

from pydantic import BaseModel, Field


class SensorReading(BaseModel):
    """
    Canonical IoT sensor message schema.
    This is the hard contract shared between firmware, server, and Part 2 pipeline.
    All numeric fields are Optional — null means the value failed physical range validation.
    """

    # ── Identity ──────────────────────────────────────────────
    device_id: str
    timestamp: datetime

    # ── DHT11 — Temperature & Humidity ─────────────────────────
    temperature_c: Optional[float] = None   # valid [-40, 85] °C
    humidity_pct:  Optional[float] = None   # valid [0, 100] %

    # ── MQ-2 — Combustible Gas Sensor ─────────────────────────
    gas_raw_adc:    Optional[int]   = None   # 0–4095 (12-bit ESP32 ADC)
    gas_voltage_v:  Optional[float] = None   # ADC voltage, valid [0, 3.3] V
    gas_rs_ohms:    Optional[float] = None   # Sensor resistance (Ohms)
    gas_pct:        Optional[float] = None   # ADC as % of full scale [0, 100]
    gas_alarm:      Optional[bool]  = None   # MQ-2 DO pin — True = gas above threshold
    voc_index:      Optional[float] = None   # RS/R0 ratio, valid [0, 500] (None if uncalibrated)

    # ── Device telemetry ──────────────────────────────────────
    rssi_dbm:     Optional[int]  = None
    seq_id:       int
    buffered:     bool = False
    anomaly_flag: bool = False

    # ── Server-added enrichment (not in device payload) ───────
    received_at:      Optional[datetime] = None
    latency_ms:       Optional[int]      = None
    validation_errors: list[str]         = Field(default_factory=list)
    ai_anomaly_score:  Optional[float]   = None


class SensorReadingCreate(SensorReading):
    """Used internally when inserting into DB — server fields are populated."""
    received_at: datetime
