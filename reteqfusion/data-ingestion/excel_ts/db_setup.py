"""
DB bootstrap for the Excel ETL pipeline.

Call ensure_tables() once at startup:
  - Creates cogen_readings (hypertable) and excel_ingestion_log if they don't exist.
  - Safe to run repeatedly (all DDL uses IF NOT EXISTS).
  - Does NOT drop or truncate anything.
"""

import logging

import psycopg2

from config import DSN
from schema import DB_COLS

log = logging.getLogger(__name__)

# ── DDL ────────────────────────────────────────────────────────────

_COGEN_READINGS_DDL = """\
CREATE TABLE IF NOT EXISTS cogen_readings (
    ts          TIMESTAMPTZ NOT NULL,
    machine_id  TEXT        NOT NULL,
    source_file TEXT,
    {col_defs}
);
"""

_COGEN_UNIQUE = """\
DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'cogen_readings_ts_machine_id_key'
    ) THEN
        ALTER TABLE cogen_readings
            ADD CONSTRAINT cogen_readings_ts_machine_id_key
            UNIQUE (ts, machine_id);
    END IF;
END
$$;
"""

_COGEN_HYPERTABLE = """\
SELECT create_hypertable(
    'cogen_readings', 'ts',
    chunk_time_interval => INTERVAL '1 month',
    if_not_exists       => TRUE
);
"""

_LOG_DDL = """\
CREATE TABLE IF NOT EXISTS excel_ingestion_log (
    id            BIGSERIAL   PRIMARY KEY,
    ingested_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    filename      TEXT        NOT NULL,
    file_hash     TEXT        NOT NULL,
    machine_id    TEXT        NOT NULL,
    status        TEXT        NOT NULL,
    rows_inserted INTEGER     DEFAULT 0,
    rows_audited  INTEGER     DEFAULT 0,
    error_msg     TEXT
);

CREATE INDEX IF NOT EXISTS excel_ingestion_log_hash
    ON excel_ingestion_log (file_hash);

CREATE INDEX IF NOT EXISTS excel_ingestion_log_machine
    ON excel_ingestion_log (machine_id, ingested_at DESC);
"""

_FORECAST_DDL = """\
CREATE TABLE IF NOT EXISTS cogen_forecasts (
    machine_id     TEXT             NOT NULL,
    model_name     TEXT             NOT NULL,
    target_metric  TEXT             NOT NULL,
    series_grain   TEXT             NOT NULL,
    forecast_ts    TIMESTAMPTZ      NOT NULL,
    horizon_index  INTEGER          NOT NULL,
    horizon_label  TEXT             NOT NULL,
    yhat           DOUBLE PRECISION NOT NULL,
    yhat_lower     DOUBLE PRECISION,
    yhat_upper     DOUBLE PRECISION,
    train_start    TIMESTAMPTZ,
    train_end      TIMESTAMPTZ,
    generated_at   TIMESTAMPTZ      NOT NULL DEFAULT NOW(),
    actual_value   DOUBLE PRECISION,
    metadata       JSONB            NOT NULL DEFAULT '{}'::jsonb,
    PRIMARY KEY (machine_id, model_name, target_metric, series_grain, forecast_ts)
);

CREATE INDEX IF NOT EXISTS cogen_forecasts_machine_model_ts
    ON cogen_forecasts (machine_id, model_name, forecast_ts DESC);

CREATE INDEX IF NOT EXISTS cogen_forecasts_generated_at
    ON cogen_forecasts (generated_at DESC);
"""


# ── Public API ─────────────────────────────────────────────────────

def ensure_tables() -> None:
    """Create cogen tables required by ETL and downstream analytics."""
    col_defs = ",\n    ".join(f"{c} DOUBLE PRECISION" for c in DB_COLS)
    cogen_ddl = _COGEN_READINGS_DDL.format(col_defs=col_defs)

    with psycopg2.connect(DSN) as conn:
        with conn.cursor() as cur:
            # 1. cogen_readings table
            cur.execute(cogen_ddl)
            # 2. Unique constraint (required for ON CONFLICT upsert)
            #    Must be added before create_hypertable in TimescaleDB.
            conn.commit()
            cur.execute(_COGEN_UNIQUE)
            conn.commit()
            # 3. Promote to hypertable (no-op if already one)
            cur.execute(_COGEN_HYPERTABLE)
            conn.commit()
            # 4. Ingestion log table
            cur.execute(_LOG_DDL)
            conn.commit()
            # 5. Forecast storage table
            cur.execute(_FORECAST_DDL)
            conn.commit()

    log.info("[DB] Tables ready: cogen_readings, excel_ingestion_log, cogen_forecasts")
