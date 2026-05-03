"""
CLI entry point for the Excel ETL pipeline.

Usage
-----
# Ingest all .xlsx files in a directory
python run.py --dir ../../data/excelts --machine-id kilani-cogen

# Ingest a single file
python run.py --file ../../data/excelts/avril-report1_2442026.xlsx --machine-id kilani-cogen

# Dry-run: extract + transform only, no DB writes
python run.py --dir ../../data/excelts --machine-id kilani-cogen --dry-run
"""

import argparse
import logging
import sys
from pathlib import Path

import db_setup
import pipeline

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-8s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    stream=sys.stdout,
)
log = logging.getLogger(__name__)


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ingest Kilani Group cogeneration Excel reports into TimescaleDB."
    )
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--dir", type=Path, help="Directory containing .xlsx files")
    group.add_argument("--file", type=Path, help="Single .xlsx file to ingest")
    parser.add_argument(
        "--machine-id",
        required=True,
        help="Logical machine identifier stored in DB (e.g. kilani-cogen)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Parse and transform only — do not write to DB or audit files",
    )
    return parser.parse_args()


def _dry_run(path: Path) -> None:
    import extract as extractor
    import transform as transformer

    log.info("[DRY-RUN] %s", path.name)
    extracted = extractor.extract(path)
    log.info(
        "  valid columns  : %d", len(extracted["records"])
    )
    log.info(
        "  missing-ts cols: %d", len(extracted["missing_ts_cols"])
    )
    transformed = transformer.transform(extracted["records"], path.name)
    log.info(
        "  unique timestamps after dedup: %d", len(transformed["clean"])
    )
    log.info(
        "  within-file dup rows (audit) : %d", len(transformed["duplicates"])
    )


def main() -> None:
    args = _parse_args()

    if not args.dry_run:
        # Ensure cogen_readings + excel_ingestion_log tables exist before any DB work
        db_setup.ensure_tables()

    if args.dry_run:
        files = (
            sorted(args.dir.glob("*.xlsx")) if args.dir
            else [args.file]
        )
        for f in files:
            _dry_run(f)
        return

    if args.file:
        result = pipeline.run_file(args.file, args.machine_id)
        results = [result]
    else:
        results = pipeline.run_directory(args.dir, args.machine_id)

    # Print final table
    print()
    print(f"{'File':<45} {'Status':<10} {'Inserted':>10} {'Audited':>10}")
    print("-" * 80)
    for r in results:
        err = f"  ← {r['error']}" if r.get("error") else ""
        print(
            f"{r['file']:<45} {r['status']:<10} "
            f"{r['rows_inserted']:>10} {r['rows_audited']:>10}{err}"
        )
    print()

    has_error = any(r["status"] == "error" for r in results)
    sys.exit(1 if has_error else 0)


if __name__ == "__main__":
    main()
