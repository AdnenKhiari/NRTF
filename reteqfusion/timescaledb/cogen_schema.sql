-- ─────────────────────────────────────────────────────────────────
--  ReTeqFusion — Excel ETL Schema (Part 2)
--  Run once to provision tables for cogeneration plant data.
--
--  psql -h localhost -U reteq -d reteq -f timescaledb/cogen_schema.sql
-- ─────────────────────────────────────────────────────────────────

-- ── Ingestion log (idempotency + audit trail) ─────────────────────
--  One row per processed file. MD5 hash prevents re-ingestion.

CREATE TABLE IF NOT EXISTS excel_ingestion_log (
    id             BIGSERIAL    PRIMARY KEY,
    filename       TEXT         NOT NULL,
    file_hash      TEXT         NOT NULL UNIQUE,
    machine_id     TEXT         NOT NULL,
    status         TEXT         NOT NULL,   -- 'ok' | 'skipped' | 'error'
    rows_inserted  INTEGER      DEFAULT 0,
    rows_audited   INTEGER      DEFAULT 0,
    ingested_at    TIMESTAMPTZ  NOT NULL DEFAULT NOW(),
    error_msg      TEXT
);

CREATE INDEX IF NOT EXISTS excel_ingestion_log_machine
    ON excel_ingestion_log (machine_id, ingested_at DESC);

-- ── Cogeneration readings (main time-series table) ────────────────
--  One row per (timestamp, machine).
--  All measurement columns are nullable — sporadic NaN is normal.

CREATE TABLE IF NOT EXISTS cogen_readings (
    ts                               TIMESTAMPTZ      NOT NULL,
    machine_id                       TEXT             NOT NULL,
    source_file                      TEXT,

    -- Gas system
    gaz_consommation_nm3             DOUBLE PRECISION,
    gaz_debit_nm3h                   DOUBLE PRECISION,

    -- Electrical output
    puissance_nette_kw               DOUBLE PRECISION,
    puissance_brute_kw               DOUBLE PRECISION,
    energie_alternateur_kwh          DOUBLE PRECISION,
    energie_reactive_kvarh           DOUBLE PRECISION,
    heure_fonctionnement             DOUBLE PRECISION,
    voltage_v                        DOUBLE PRECISION,
    courant_p1_a                     DOUBLE PRECISION,
    courant_p2_a                     DOUBLE PRECISION,
    courant_p3_a                     DOUBLE PRECISION,
    facteur_puissance                DOUBLE PRECISION,
    vitesse_rpm                      DOUBLE PRECISION,

    -- Auxiliary consumption
    energie_auxiliaire_kwh           DOUBLE PRECISION,

    -- Cold water circuit (eau glacée — FM01/TT01/TT02)
    eau_glacee_debit_m3h             DOUBLE PRECISION,
    eau_glacee_temp_entree_c         DOUBLE PRECISION,
    eau_glacee_temp_sortie_c         DOUBLE PRECISION,
    eau_glacee_energie_kwh           DOUBLE PRECISION,
    eau_glacee_puissance_kw          DOUBLE PRECISION,

    -- Hot water recovery circuit (eau chaude récupérée — FM02/TT03/TT04)
    eau_chaude_rec_debit_m3h         DOUBLE PRECISION,
    eau_chaude_rec_temp_entree_c     DOUBLE PRECISION,
    eau_chaude_rec_temp_sortie_c     DOUBLE PRECISION,
    eau_chaude_rec_energie_kwh       DOUBLE PRECISION,
    eau_chaude_rec_puissance_kw      DOUBLE PRECISION,

    -- Alpha Sanitaire circuit (TT07/TT08)
    alpha_san_debit_m3h              DOUBLE PRECISION,
    alpha_san_temp_entree_c          DOUBLE PRECISION,
    alpha_san_temp_sortie_c          DOUBLE PRECISION,
    alpha_san_energie_kwh            DOUBLE PRECISION,
    alpha_san_puissance_kw           DOUBLE PRECISION,
    alpha_san_consigne_temp_c        DOUBLE PRECISION,
    alpha_san_lecture_temp_c         DOUBLE PRECISION,

    -- Alpha heating circuit (TT09/TT10)
    alpha_debit_m3h                  DOUBLE PRECISION,
    alpha_temp_entree_c              DOUBLE PRECISION,
    alpha_temp_sortie_c              DOUBLE PRECISION,
    alpha_energie_kwh                DOUBLE PRECISION,
    alpha_puissance_kw               DOUBLE PRECISION,
    alpha_consigne_temp_c            DOUBLE PRECISION,
    alpha_lecture_temp_c             DOUBLE PRECISION,

    -- Gamma circuit (TT13/TT14)
    gamma_debit_m3h                  DOUBLE PRECISION,
    gamma_temp_entree_c              DOUBLE PRECISION,
    gamma_temp_sortie_c              DOUBLE PRECISION,
    gamma_energie_kwh                DOUBLE PRECISION,
    gamma_puissance_kw               DOUBLE PRECISION,
    gamma_consigne_temp_c            DOUBLE PRECISION,
    gamma_lecture_temp_c             DOUBLE PRECISION,

    -- Plant efficiency
    rendement_electrique_pct         DOUBLE PRECISION,
    rendement_thermique_pct          DOUBLE PRECISION,
    rendement_total_pct              DOUBLE PRECISION,

    -- Grid trading (STEG)
    steg_energie_positive_kwh        DOUBLE PRECISION,
    steg_energie_negative_kwh        DOUBLE PRECISION,
    production_energie_positive_kwh  DOUBLE PRECISION,
    production_energie_negative_kwh  DOUBLE PRECISION,

    PRIMARY KEY (ts, machine_id)
);

SELECT create_hypertable(
    'cogen_readings', 'ts',
    chunk_time_interval => INTERVAL '7 days',
    if_not_exists       => TRUE
);

CREATE INDEX IF NOT EXISTS cogen_readings_machine_ts
    ON cogen_readings (machine_id, ts DESC);

-- Continuous aggregate: hourly averages for Grafana
CREATE MATERIALIZED VIEW IF NOT EXISTS cogen_readings_1h
WITH (timescaledb.continuous) AS
SELECT
    time_bucket('1 hour', ts)           AS bucket,
    machine_id,
    AVG(puissance_nette_kw)             AS avg_puissance_nette_kw,
    AVG(puissance_brute_kw)             AS avg_puissance_brute_kw,
    AVG(gaz_debit_nm3h)                 AS avg_gaz_debit_nm3h,
    SUM(gaz_consommation_nm3)           AS sum_gaz_consommation_nm3,
    SUM(energie_alternateur_kwh)        AS sum_energie_alternateur_kwh,
    AVG(rendement_electrique_pct)       AS avg_rendement_electrique_pct,
    AVG(rendement_thermique_pct)        AS avg_rendement_thermique_pct,
    AVG(rendement_total_pct)            AS avg_rendement_total_pct,
    AVG(voltage_v)                      AS avg_voltage_v,
    AVG(vitesse_rpm)                    AS avg_vitesse_rpm,
    AVG(eau_glacee_temp_entree_c)       AS avg_eau_glacee_temp_entree_c,
    AVG(eau_glacee_temp_sortie_c)       AS avg_eau_glacee_temp_sortie_c,
    COUNT(*)                            AS row_count
FROM cogen_readings
GROUP BY bucket, machine_id
WITH NO DATA;

SELECT add_continuous_aggregate_policy(
    'cogen_readings_1h',
    start_offset      => INTERVAL '2 hours',
    end_offset        => INTERVAL '1 hour',
    schedule_interval => INTERVAL '1 hour',
    if_not_exists     => TRUE
);
