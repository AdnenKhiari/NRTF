# Data Ingestion Pipeline

> **Status:** Placeholder — to be implemented as Part 2 of the ReTeqFusion system.

---

## Purpose

This module handles ingestion of heterogeneous industrial energy documents and merges them with the IoT sensor data collected in Part 1.

### Planned Input Formats

| Format | Source | Examples |
|--------|--------|---------|
| PDF    | Energy invoices, scanned bills | CAT tri-generation plant bills |
| Excel / CSV | SCADA exports, meter exports | Hourly energy consumption tables |
| Images | Scanned documents, meter photos | OCR → structured data |
| Word / DOCX | Technical reports | Process documentation |

### Planned Output

- Normalized energy records (canonical unit: kWh)
- CO2 emission estimates (applying emission factors)
- Merged time-series: document data + IoT sensor readings from Part 1 API

---

## Planned Architecture

```
raw_documents/
    │
    ▼
Document Router (by MIME type / extension)
    ├── PDF → pdfplumber / pypdf2 + OCR fallback (pytesseract / easyocr)
    ├── Excel → pandas / openpyxl
    ├── Image → OCR (easyocr) → structured extraction
    └── DOCX → python-docx
    │
    ▼
AI Enhancement Layer
    ├── Field extraction (LLM or named entity recognition)
    ├── Unit normalization (kWh canonical)
    ├── Confidence scoring per extracted field
    └── Human-in-the-loop review queue for low-confidence extractions
    │
    ▼
Merge Engine
    ├── Query Part 1 IoT API: GET /api/v1/readings?from=&to=
    ├── Align document data to IoT time windows
    ├── Data quality scoring (uses buffered + seq_id flags from Part 1)
    └── Write to merged_records table (PostgreSQL)
    │
    ▼
Dashboard & Reports
    ├── Grafana: document vs sensor energy comparison
    ├── CO2 emission estimation dashboard
    └── Data quality heatmap (IoT uptime × document completeness)
```

---

## Integration with Part 1 (IoT Server)

The IoT server exposes these endpoints for consumption by this pipeline:

```
GET /api/v1/readings?from={ISO}&to={ISO}&fields=energy_kwh,co2_ppm,temperature_c
GET /api/v1/readings/latest
GET /api/v1/health
```

**Important:** The JSON schema is a hard contract. Do not rename fields.

Key fields consumed by this pipeline:
- `energy_kwh` — canonical energy unit for normalization
- `co2_ppm` — direct input to CO2 emission estimation
- `temperature_c` — thermal circuit context
- `anomaly_flag` + `buffered` + `seq_id` — data quality flags

---

## Planned Directory Structure

```
data-ingestion/
├── docker-compose.yml           # Standalone or extends root compose
├── requirements.txt
├── app/
│   ├── main.py                  # FastAPI app or CLI entry point
│   ├── config.py
│   ├── routers/
│   │   ├── ingest.py            # POST /ingest — upload a document
│   │   ├── jobs.py              # GET /jobs — processing status
│   │   └── merged.py            # GET /merged — query merged records
│   ├── parsers/
│   │   ├── base.py
│   │   ├── pdf_parser.py
│   │   ├── excel_parser.py
│   │   ├── image_parser.py      # OCR pipeline
│   │   └── docx_parser.py
│   ├── ai/
│   │   ├── extractor.py         # LLM / NER field extraction
│   │   ├── normalizer.py        # Unit normalization
│   │   └── confidence.py        # Confidence scoring
│   ├── merge/
│   │   ├── iot_client.py        # HTTP client for Part 1 API
│   │   └── engine.py            # Merge logic
│   └── db/
│       ├── engine.py            # Shared PostgreSQL connection
│       └── models.py            # merged_records, document_jobs tables
├── raw_documents/               # Upload staging area (gitignored)
└── notebooks/                   # Exploratory analysis
    └── exploration.ipynb
```

---

## Getting Started (once implemented)

```bash
# From project root
docker compose -f docker-compose.yml -f data-ingestion/docker-compose.yml up
```
