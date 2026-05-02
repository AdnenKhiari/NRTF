# ReTeqFusion — Industrial IoT Platform

> **Part 1 of 3** — IoT Data Collection, Real-time Processing & AI-ready Server  
> INSAT Hackathon · ReTeqFusion Challenge

---

## Architecture

```
ESP32-S3 Devices
      │ MQTT/TLS :8883
      ▼
┌──────────────────────────────────────────────────────────────────┐
│  EMQX 5 (MQTT Broker)                                            │
│  Dashboard → :18083                                              │
│                                                                  │
│  Rule Engine ──[Flow 1]──► TimescaleDB  (raw_readings)           │
│                             direct SQL insert, always-on         │
│                                                                  │
│  MQTT subscriber ──[Flow 2]──► FastAPI Server :8000              │
│                                 validate → enrich → AI → alert   │
└──────────────────────────────────────────────────────────────────┘
                                        │
                         ┌──────────────┴──────────────┐
                         │                             │
                   TimescaleDB                    Alerting
                (processed_readings)         webhook / structured log
                         │
                    Background Jobs (APScheduler)
                    ├── KPI aggregation → kpi_snapshots
                    ├── Uptime monitoring → uptime_windows
                    ├── AI model training (IsolationForest)
                    └── Unsupervised analysis (stub)

Prometheus ──scrapes──► FastAPI /metrics · EMQX :18083 · PG Exporter
Grafana ──reads──► TimescaleDB (sensor data) + Prometheus (ops metrics)
```

---

## Quick Start

### 1. Prerequisites

- Docker + Docker Compose v2
- `openssl` (for cert generation)

### 2. Configure environment

```bash
cp .env.example .env
# Edit .env — change passwords before any networked deployment
```

### 3. Start the full stack

```bash
make up
# OR: docker compose up -d --build
```

Wait ~30s for all services to initialize.

### 4. Verify

| Service | URL | Default Credentials |
|---------|-----|---------------------|
| FastAPI Docs | http://localhost:8000/docs | — |
| EMQX Dashboard | http://localhost:18083 | admin / Admin@ReTeq1 |
| Grafana | http://localhost:3000 | admin / Admin@ReTeq1 |
| Prometheus | http://localhost:9090 | — |
| TimescaleDB | localhost:5432 | reteq / reteqpass |

```bash
# Health check
curl http://localhost:8000/api/v1/health/ping

# Full health with device list
curl http://localhost:8000/api/v1/health | python3 -m json.tool

# Live SSE stream
curl -N http://localhost:8000/api/v1/stream
```

---

## API Reference

| Method | Endpoint | Description |
|--------|----------|-------------|
| GET | `/api/v1/health/ping` | Liveness probe |
| GET | `/api/v1/health` | Full health + device metrics |
| GET | `/api/v1/readings/latest` | Latest reading per device |
| GET | `/api/v1/readings?from=&to=&device_id=&fields=` | Time-range query |
| GET | `/api/v1/devices` | List known devices |
| GET | `/api/v1/devices/{id}` | Device detail + uptime % |
| GET | `/api/v1/stream` | SSE live feed |
| GET | `/metrics` | Prometheus metrics |
| GET | `/docs` | OpenAPI/Swagger UI |

**Filtering examples:**
```bash
# Last hour, CO2 and energy only
curl "http://localhost:8000/api/v1/readings?from=2026-05-02T00:00:00Z&fields=co2_ppm,energy_kwh"

# Anomalies only from a specific device
curl "http://localhost:8000/api/v1/readings?device_id=esp32-reteq-001&anomaly_only=true"
```

---

## Environment Variables

| Variable | Default | Description |
|----------|---------|-------------|
| `EMQX_DASHBOARD_PASS` | `Admin@ReTeq1` | EMQX web UI password |
| `MQTT_SERVER_USER` | `reteq-server` | Server MQTT username |
| `MQTT_SERVER_PASS` | `ServerPass@1` | Server MQTT password |
| `DEVICE_DEFAULT_PASS` | `DevicePass@1` | Default device password |
| `TIMESCALEDB_DB` | `reteq` | Database name |
| `TIMESCALEDB_USER` | `reteq` | DB username |
| `TIMESCALEDB_PASS` | `reteqpass` | DB password |
| `GRAFANA_PASS` | `Admin@ReTeq1` | Grafana admin password |
| `ALERT_WEBHOOK_URL` | _(empty)_ | Webhook for external alerts (Slack, PagerDuty) |
| `ALERT_DEVICE_OFFLINE_AFTER_SECONDS` | `300` | Seconds before device is marked offline |
| `KPI_JOB_INTERVAL_SECONDS` | `300` | KPI aggregation interval |
| `TRAINING_JOB_INTERVAL_HOURS` | `24` | AI model retraining interval |

---

## TLS Certificates

```bash
# Generate self-signed CA + server cert (one-time)
make certs

# Manual
bash certs/gen-certs.sh
```

Flash `certs/ca.crt` to the ESP32. The device uses it to verify the broker.

---

## Project Structure

```
reteqfusion/
├── docker-compose.yml       Full stack
├── .env.example             All env vars with safe defaults
├── Makefile                 make up | down | logs | certs | test-api
├── certs/                   TLS certificates (gitignored)
├── emqx/                    EMQX config + bootstrap script
├── timescaledb/             init.sql — schema + hypertables + aggregates
├── server/                  FastAPI application
│   └── app/
│       ├── main.py          Entry point + lifespan
│       ├── config.py        All config via env vars
│       ├── models/          Pydantic schemas (the contract)
│       ├── db/              TimescaleDB repositories
│       ├── mqtt/            aiomqtt subscriber (Flow 2)
│       ├── pipeline/        Stage-based processing pipeline
│       ├── core/            Validator + gap detector
│       ├── api/v1/          REST API + SSE stream
│       ├── alerting/        Dispatcher + pluggable backends
│       ├── ai/              ML models (IsolationForest + imputer)
│       ├── jobs/            APScheduler background jobs
│       └── metrics/         Prometheus custom metrics
├── prometheus/              Scrape config
├── grafana/                 Auto-provisioned dashboards + datasources
├── firmware/                ESP32-S3 client (see README)
└── data-ingestion/          Part 2 placeholder (document pipeline)
```

---

## Extending the System

### Add a new alert rule
Edit [`server/app/alerting/rules.py`](server/app/alerting/rules.py) — add a new function `rule_*(ctx) -> AlertEvent | None` and append to `ALL_RULES`.

### Add a new alert backend (e.g. Slack, PagerDuty, SMS)
1. Create `server/app/alerting/backends/your_backend.py` extending `AlertBackend`
2. Register in `main.py` `_register_alert_backends()`

### Add a new pipeline stage
1. Create `server/app/pipeline/stages/your_stage.py` extending `Stage`
2. Add to `self._stages` list in `server/app/pipeline/orchestrator.py`

### Add an AI model
1. Implement `BaseModel` + `BaseTrainer` in `server/app/ai/models/`
2. Register in `model_registry` from `main.py`
3. The `InferenceStage` picks it up automatically

### Add a background job
1. Create `server/app/jobs/your_job.py` with an `async def run_*() -> None`
2. Add to `register_jobs()` in `server/app/jobs/scheduler.py`

---

## Part 2 — Document Ingestion Pipeline

See [`data-ingestion/README.md`](data-ingestion/README.md).  
Consumes Part 1 API at `GET /api/v1/readings?from=&to=` to merge IoT data with industrial documents.

## Part 3

- **Track A:** TFLite Micro on ESP32-S3 — on-device inference using `anomaly_flag` as ground truth
- **Track B:** Waste heat recovery mapping using `temperature_c` + `energy_kwh`
