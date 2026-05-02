"""
Orchestrator — runs the full ETL pipeline for one .xlsx file.

Steps
-----
1. MD5 check  → skip if already ingested (Rule 3)
2. Extract    → parse transposed Excel into raw records
3. Transform  → deduplicate within file (Rule 2)
4. Audit      → write CSVs for Rules 1 and 2
5. Load       → upsert to TimescaleDB; detect cross-file dups (Rule 2 cross-file)
6. Log        → write result to excel_ingestion_log

Returns a status dict so run.py can print a summary.
"""

import logging
from pathlib import Path

import audit
import extract as extractor
import load
import transform as transformer

log = logging.getLogger(__name__)


def run_file(path: Path, machine_id: str) -> dict:
    filename = path.name
    stem = path.stem
    result = {
        "file": filename,
        "status": "error",
        "rows_inserted": 0,
        "rows_audited": 0,
        "error": None,
    }

    try:
        # ── Step 1: MD5 idempotency guard (Rule 3) ────────────────
        extracted = extractor.extract(path)
        file_hash = extracted["md5"]

        if load.hash_exists(file_hash):
            log.info("[SKIP] %s — already ingested (hash match)", filename)
            result["status"] = "skipped"
            return result

        # ── Step 2 already done: extract() ran above ──────────────
        records = extracted["records"]
        missing_ts_cols = extracted["missing_ts_cols"]

        # ── Step 3: within-file dedup (Rule 2) ────────────────────
        transformed = transformer.transform(records, filename)
        clean = transformed["clean"]
        within_file_dups = transformed["duplicates"]

        # ── Step 4: audit CSVs ────────────────────────────────────
        # Rule 1 — missing timestamps
        audit.write_missing(missing_ts_cols, stem)

        # Rule 2 — within-file duplicates
        audit.write_duplicates(within_file_dups, stem)

        rows_audited = len(missing_ts_cols) + len(within_file_dups)

        # ── Step 5: load + cross-file dup detection ───────────────
        load_result = load.insert(clean, machine_id, source_file=filename)
        rows_inserted = load_result["rows_inserted"]
        cross_file_dups = load_result["cross_file_duplicates"]

        # Audit cross-file duplicates under the same duplicate CSV
        if cross_file_dups:
            # Tag them with source before writing so it's clear they came from DB
            tagged = [{"ts": r["ts"], **r} for r in cross_file_dups]
            audit.write_duplicates(tagged, f"{stem}_crossfile")
            rows_audited += len(cross_file_dups)

        # ── Step 6: log ingestion ─────────────────────────────────
        load.log_ingestion(
            filename=filename,
            file_hash=file_hash,
            machine_id=machine_id,
            status="ok",
            rows_inserted=rows_inserted,
            rows_audited=rows_audited,
        )

        result.update({
            "status": "ok",
            "rows_inserted": rows_inserted,
            "rows_audited": rows_audited,
        })
        log.info(
            "[DONE] %s — inserted=%d audited=%d",
            filename, rows_inserted, rows_audited,
        )

    except Exception as exc:
        log.exception("[ERROR] %s — %s", filename, exc)
        result["error"] = str(exc)
        try:
            load.log_ingestion(
                filename=filename,
                file_hash=extracted.get("md5", ""),
                machine_id=machine_id,
                status="error",
                error_msg=str(exc),
            )
        except Exception:
            pass

    return result


def run_directory(directory: Path, machine_id: str) -> list[dict]:
    files = sorted(directory.glob("*.xlsx"))
    if not files:
        log.warning("[WARN] No .xlsx files found in %s", directory)
        return []

    log.info("[START] Processing %d files in %s", len(files), directory)
    results = []
    for f in files:
        results.append(run_file(f, machine_id))

    ok = sum(1 for r in results if r["status"] == "ok")
    skipped = sum(1 for r in results if r["status"] == "skipped")
    errors = sum(1 for r in results if r["status"] == "error")
    total_rows = sum(r["rows_inserted"] for r in results)
    log.info(
        "[SUMMARY] ok=%d skipped=%d errors=%d total_rows_inserted=%d",
        ok, skipped, errors, total_rows,
    )
    return results
