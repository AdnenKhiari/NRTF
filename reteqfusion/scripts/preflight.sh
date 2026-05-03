#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
#  ReTeqFusion — Pre-flight validation
#  Run automatically by `make up` before starting the stack.
#
#  Checks:
#    1. Docker daemon is running
#    2. openssl is available (needed for cert generation)
#    3. .env file exists (fail with instructions if not)
#    4. All required .env variables are non-empty
#    5. Warn if insecure example passwords are used outside dev
# ─────────────────────────────────────────────────────────────
set -euo pipefail

RED='\033[0;31m'
YEL='\033[1;33m'
GRN='\033[0;32m'
BLD='\033[1m'
NC='\033[0m'

ERRORS=0

fail() { echo -e "${RED}  ✗ $*${NC}";  ERRORS=$((ERRORS + 1)); }
warn() { echo -e "${YEL}  ⚠ $*${NC}"; }
ok()   { echo -e "${GRN}  ✓ $*${NC}"; }

# Resolve project root regardless of where the script is called from
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"

echo ""
echo -e "${BLD}ReTeqFusion — pre-flight checks${NC}"
echo "──────────────────────────────────────────────────────────"

# ── 1. Docker daemon ──────────────────────────────────────────
if ! docker info &>/dev/null; then
    fail "Docker daemon is not running. Start Docker Desktop and retry."
else
    ok "Docker daemon is running."
fi

# ── 2. docker compose (v2) ────────────────────────────────────
if ! docker compose version &>/dev/null; then
    fail "'docker compose' (v2) not found. Upgrade Docker Desktop or install the Compose plugin."
else
    ok "docker compose v2 is available."
fi

# ── 3. openssl ────────────────────────────────────────────────
if ! command -v openssl &>/dev/null; then
    fail "'openssl' not found. Install it (macOS: brew install openssl) and retry."
else
    ok "openssl is available."
fi

# ── 4. .env file ──────────────────────────────────────────────
ENV_FILE="$PROJECT_ROOT/.env"
if [ ! -f "$ENV_FILE" ]; then
    echo ""
    echo -e "${RED}  ✗ .env file not found.${NC}"
    echo ""
    echo "     Create it from the example template and fill in your values:"
    echo ""
    echo "         cp .env.example .env"
    echo "         \$EDITOR .env"
    echo ""
    echo "──────────────────────────────────────────────────────────"
    echo -e "${RED}Pre-flight failed. Fix the issue above and re-run 'make up'.${NC}"
    echo ""
    exit 1
fi
ok ".env file found."

# Load .env (silently — values are used for validation only)
set -a
# shellcheck source=/dev/null
source "$ENV_FILE"
set +a

# ── 5. Required variables ─────────────────────────────────────
REQUIRED_VARS=(
    EMQX_NODE_COOKIE
    EMQX_DASHBOARD_PASS
    MQTT_SERVER_USER
    MQTT_SERVER_PASS
    DEVICE_DEFAULT_PASS
    TIMESCALEDB_DB
    TIMESCALEDB_USER
    TIMESCALEDB_PASS
    GRAFANA_USER
    GRAFANA_PASS
)

echo ""
echo "  Checking required environment variables..."
for var in "${REQUIRED_VARS[@]}"; do
    val="${!var:-}"
    if [ -z "$val" ]; then
        fail "$var is not set (or empty) in .env"
    else
        ok "$var is configured."
    fi
done

# ── 6. Insecure default password warning (non-dev envs) ───────
EXAMPLE_DEFAULTS=(
    "reteqfusion_cookie_secret_change_me"
    "Admin@ReTeq1"
    "ServerPass@1"
    "DevicePass@1"
    "reteqpass"
)
CURRENT_ENV="${APP_ENV:-development}"
if [ "$CURRENT_ENV" != "development" ]; then
    echo ""
    echo "  Checking for example default passwords (APP_ENV=$CURRENT_ENV)..."
    for var in "${REQUIRED_VARS[@]}"; do
        val="${!var:-}"
        for default in "${EXAMPLE_DEFAULTS[@]}"; do
            if [ "$val" = "$default" ]; then
                warn "$var is still set to an example default — change it before deployment."
            fi
        done
    done
fi

# ── Summary ───────────────────────────────────────────────────
echo ""
echo "──────────────────────────────────────────────────────────"
if [ "$ERRORS" -gt 0 ]; then
    echo -e "${RED}Pre-flight failed with $ERRORS error(s). Fix them and re-run 'make up'.${NC}"
    echo ""
    exit 1
fi
echo -e "${GRN}All pre-flight checks passed.${NC}"
echo ""

# ── Excel ingestion DB prep (informational, non-blocking) ─────
echo ""
echo -e "${BLD}Excel ingestion DB preparation${NC}"
echo "──────────────────────────────────────────────────────────"
INGESTION_SETUP="$PROJECT_ROOT/data-ingestion/excel_ts/db_setup.py"
if [ -f "$INGESTION_SETUP" ]; then
    if command -v python3 &>/dev/null; then
        if python3 - <<'PYEOF' 2>/dev/null
import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath('.')),
                                'data-ingestion', 'excel_ts'))
PYEOF
        :; fi
        ok "db_setup.py found — run it before first ingestion:"
        echo "       cd data-ingestion/excel_ts && python3 -c 'import db_setup; db_setup.ensure_tables()'"
    else
        warn "python3 not found — cannot validate db_setup.py."
    fi
else
    warn "data-ingestion/excel_ts/db_setup.py not found."
fi
echo ""
