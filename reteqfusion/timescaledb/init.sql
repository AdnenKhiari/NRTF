-- ─────────────────────────────────────────────────────────────────
--  ReTeqFusion — TimescaleDB Schema Initialization
--  This script runs once on first container start.
-- ─────────────────────────────────────────────────────────────────

CREATE EXTENSION IF NOT EXISTS timescaledb;

-- ── Flow 1: Raw Readings ──────────────────────────────────────────
--  Written directly by EMQX Rule Engine (bypasses FastAPI).
--  Contains original JSON payload as-is. Source of truth for replay.

CREATE TABLE IF NOT EXISTS raw_readings (
    id          BIGSERIAL,
    device_id   TEXT        NOT NULL,
    ts          TIMESTAMPTZ NOT NULL,
    received_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    payload_json JSONB      NOT NULL
);

SELECT create_hypertable(
    'raw_readings', 'ts',
    chunk_time_interval => INTERVAL '1 day',
    if_not_exists       => TRUE
);

CREATE INDEX IF NOT EXISTS raw_readings_device_ts
    ON raw_readings (device_id, ts DESC);

CREATE INDEX IF NOT EXISTS raw_readings_payload_gin
    ON raw_readings USING GIN (payload_json);

-- ── Flow 2: Processed Readings ───────────────────────────────────
--  Written by FastAPI after validation, enrichment, and AI inference.
--  Nullified out-of-range values. Contains server-added enrichment fields.

CREATE TABLE IF NOT EXISTS processed_readings (
    id               BIGSERIAL,
    device_id        TEXT        NOT NULL,
    ts               TIMESTAMPTZ NOT NULL,  -- device timestamp
    received_at      TIMESTAMPTZ NOT NULL,  -- server ingestion time
    -- Sensor fields (nullable = failed physical range validation)
    temperature_c    DOUBLE PRECISION,
    humidity_pct     DOUBLE PRECISION,
    -- MQ-2 combustible gas sensor
    gas_raw_adc      INTEGER,
    gas_voltage_v    DOUBLE PRECISION,
    gas_rs_ohms      DOUBLE PRECISION,
    gas_pct          DOUBLE PRECISION,
    gas_alarm        BOOLEAN,
    voc_index        DOUBLE PRECISION,
    rssi_dbm         INTEGER,
    -- Device metadata fields
    seq_id           BIGINT,
    buffered         BOOLEAN     DEFAULT FALSE,
    anomaly_flag     BOOLEAN     DEFAULT FALSE,
    -- Server enrichment
    latency_ms       INTEGER,
    validation_errors TEXT[]     DEFAULT '{}',
    ai_anomaly_score DOUBLE PRECISION  -- populated by AI inference stage
);

SELECT create_hypertable(
    'processed_readings', 'ts',
    chunk_time_interval => INTERVAL '1 day',
    if_not_exists       => TRUE
);

CREATE INDEX IF NOT EXISTS proc_readings_device_ts
    ON processed_readings (device_id, ts DESC);

CREATE INDEX IF NOT EXISTS proc_readings_anomaly
    ON processed_readings (device_id, anomaly_flag)
    WHERE anomaly_flag = TRUE;

-- ── Device Registry ───────────────────────────────────────────────
--  Maintained by FastAPI. Tracks known devices and their health state.

CREATE TABLE IF NOT EXISTS devices (
    device_id   TEXT        PRIMARY KEY,
    first_seen  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    last_seen   TIMESTAMPTZ,
    last_seq_id BIGINT,
    gap_count   INTEGER     DEFAULT 0,
    message_count BIGINT    DEFAULT 0,
    is_online   BOOLEAN     DEFAULT FALSE,
    metadata    JSONB       DEFAULT '{}'
);

-- ── Alert Events ──────────────────────────────────────────────────
--  Immutable log of every alert fired by the alerting dispatcher.

CREATE TABLE IF NOT EXISTS alert_events (
    id          BIGSERIAL   PRIMARY KEY,
    created_at  TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    device_id   TEXT,
    alert_type  TEXT        NOT NULL,  -- device_offline, invalid_data, seq_gap, anomaly
    severity    TEXT        NOT NULL,  -- info, warning, critical
    message     TEXT        NOT NULL,
    data        JSONB
);

CREATE INDEX IF NOT EXISTS alert_events_device_created
    ON alert_events (device_id, created_at DESC);

CREATE INDEX IF NOT EXISTS alert_events_type
    ON alert_events (alert_type, created_at DESC);

-- ── Uptime Windows ────────────────────────────────────────────────
--  Populated by the uptime_monitor background job every 5 minutes.

CREATE TABLE IF NOT EXISTS uptime_windows (
    id           BIGSERIAL,
    device_id    TEXT        NOT NULL,
    window_start TIMESTAMPTZ NOT NULL,
    window_end   TIMESTAMPTZ NOT NULL,
    had_data     BOOLEAN     NOT NULL,   -- TRUE = at least 1 valid msg in window
    msg_count    INTEGER     DEFAULT 0
);

SELECT create_hypertable(
    'uptime_windows', 'window_start',
    chunk_time_interval => INTERVAL '7 days',
    if_not_exists       => TRUE
);

CREATE INDEX IF NOT EXISTS uptime_windows_device
    ON uptime_windows (device_id, window_start DESC);

-- ── KPI Snapshots ─────────────────────────────────────────────────
--  Populated by the kpi background job. Ready for Grafana consumption.

CREATE TABLE IF NOT EXISTS kpi_snapshots (
    id               BIGSERIAL,
    computed_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    device_id        TEXT        NOT NULL,
    period_start     TIMESTAMPTZ NOT NULL,
    period_end       TIMESTAMPTZ NOT NULL,
    avg_temperature_c DOUBLE PRECISION,
    avg_humidity_pct  DOUBLE PRECISION,
    avg_gas_pct       DOUBLE PRECISION,
    avg_voc_index     DOUBLE PRECISION,
    anomaly_count    INTEGER     DEFAULT 0,
    gap_count        INTEGER     DEFAULT 0,
    msg_count        INTEGER     DEFAULT 0,
    uptime_pct       DOUBLE PRECISION,
    extras           JSONB
);

SELECT create_hypertable(
    'kpi_snapshots', 'computed_at',
    chunk_time_interval => INTERVAL '30 days',
    if_not_exists       => TRUE
);

-- ── Continuous Aggregates (TimescaleDB) ───────────────────────────
--  Auto-computed 1-minute summaries for Grafana dashboards.

CREATE MATERIALIZED VIEW IF NOT EXISTS readings_1min
WITH (timescaledb.continuous) AS
SELECT
    time_bucket('1 minute', ts) AS bucket,
    device_id,
    AVG(temperature_c) AS avg_temperature_c,
    AVG(humidity_pct)  AS avg_humidity_pct,
    AVG(gas_pct)       AS avg_gas_pct,
    AVG(gas_voltage_v) AS avg_gas_voltage_v,
    AVG(voc_index)     AS avg_voc_index,
    COUNT(*)           AS msg_count,
    SUM(CASE WHEN anomaly_flag THEN 1 ELSE 0 END) AS anomaly_count
FROM processed_readings
GROUP BY bucket, device_id
WITH NO DATA;

-- Refresh policy: keep 1-min aggregates up to date automatically
SELECT add_continuous_aggregate_policy(
    'readings_1min',
    start_offset => INTERVAL '10 minutes',
    end_offset   => INTERVAL '1 minute',
    schedule_interval => INTERVAL '1 minute',
    if_not_exists => TRUE
);

-- Data retention: keep raw/processed data for 90 days, aggregates forever
SELECT add_retention_policy(
    'raw_readings',
    INTERVAL '90 days',
    if_not_exists => TRUE
);

SELECT add_retention_policy(
    'processed_readings',
    INTERVAL '90 days',
    if_not_exists => TRUE
);
