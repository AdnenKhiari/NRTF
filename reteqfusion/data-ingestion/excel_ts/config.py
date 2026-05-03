import os
from pathlib import Path

from dotenv import load_dotenv

# .env lives two levels up: excel_ts/ → data-ingestion/ → reteqfusion/
_ENV_FILE = Path(__file__).parents[2] / ".env"
load_dotenv(_ENV_FILE)

DB_HOST: str = os.getenv("TIMESCALEDB_HOST", "localhost")
DB_PORT: int = int(os.getenv("TIMESCALEDB_PORT", "5432"))
DB_NAME: str = os.getenv("TIMESCALEDB_DB", "reteq")
DB_USER: str = os.getenv("TIMESCALEDB_USER", "reteq")
DB_PASS: str = os.getenv("TIMESCALEDB_PASS", "reteqpass")

DSN = (
    f"dbname={DB_NAME} user={DB_USER} password={DB_PASS} "
    f"host={DB_HOST} port={DB_PORT}"
)

# Audit output directory (relative to this file)
AUDIT_DIR: Path = Path(__file__).parent / "audit"
