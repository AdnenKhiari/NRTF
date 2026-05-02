"""
EMQX Bootstrap Script — ReTeqFusion
Runs once on docker compose up to:
  1. Create MQTT users (server identity + default device)
  2. Create PostgreSQL connector (EMQX → TimescaleDB, Flow 1 — raw data)
  3. Create rule: every IoT message → INSERT into raw_readings
"""

import os
import sys
import time
import json
import logging

import httpx

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)

# ── Config from environment ───────────────────────────────────
API      = os.environ.get("EMQX_API_URL",     "http://emqx:18083/api/v5")
API_USER = os.environ.get("EMQX_API_USER",    "admin")
API_PASS = os.environ.get("EMQX_API_PASS",    "Admin@ReTeq1")

PG_HOST  = os.environ.get("TIMESCALEDB_HOST", "timescaledb")
PG_DB    = os.environ.get("TIMESCALEDB_DB",   "reteq")
PG_USER  = os.environ.get("TIMESCALEDB_USER", "reteq")
PG_PASS  = os.environ.get("TIMESCALEDB_PASS", "reteqpass")

SERVER_USER = os.environ.get("MQTT_SERVER_USER",  "reteq-server")
SERVER_PASS = os.environ.get("MQTT_SERVER_PASS",  "ServerPass@1")
DEVICE_PASS = os.environ.get("DEVICE_DEFAULT_PASS","DevicePass@1")

AUTH_ENDPOINT = "password_based:built_in_database"

# EMQX 5.x REST API uses JWT Bearer tokens — not HTTP Basic Auth.
# We obtain a token from /api/v5/login and attach it to all requests.
client = httpx.Client(timeout=15.0)


def _login() -> None:
    """Authenticate with the EMQX dashboard and set the Bearer token on the client."""
    r = httpx.post(
        f"{API}/login",
        json={"username": API_USER, "password": API_PASS},
        timeout=15.0,
    )
    if r.status_code != 200:
        log.error("EMQX login failed: %s %s", r.status_code, r.text)
        sys.exit(1)
    token = r.json().get("token")
    if not token:
        log.error("EMQX login response missing token: %s", r.text)
        sys.exit(1)
    client.headers.update({"Authorization": f"Bearer {token}"})
    log.info("Authenticated with EMQX REST API.")


# ── Helpers ───────────────────────────────────────────────────

def wait_for_emqx(retries: int = 40, delay: float = 3.0) -> None:
    for attempt in range(1, retries + 1):
        try:
            r = client.get(f"{API}/status")
            if r.status_code == 200 and "running" in r.text:
                log.info("EMQX is ready.")
                return
        except httpx.RequestError:
            pass
        log.info(f"Waiting for EMQX... ({attempt}/{retries})")
        time.sleep(delay)
    log.error("EMQX did not become ready in time.")
    sys.exit(1)


def _post(path: str, payload: dict) -> httpx.Response:
    return client.post(f"{API}{path}", json=payload)


def _get(path: str) -> httpx.Response:
    return client.get(f"{API}{path}")


# ── Step 1: Create MQTT Users ─────────────────────────────────

def create_user(username: str, password: str, is_superuser: bool = False) -> None:
    path = f"/authentication/{AUTH_ENDPOINT}/users"
    existing = _get(f"/authentication/{AUTH_ENDPOINT}/users/{username}")
    if existing.status_code == 200:
        log.info(f"User already exists, skipping: {username}")
        return

    r = _post(path, {
        "user_id":      username,
        "password":     password,
        "is_superuser": is_superuser,
    })
    if r.status_code in (200, 201):
        log.info(f"Created user: {username}")
    else:
        log.warning(f"Could not create user {username}: {r.status_code} {r.text}")


# ── Main ──────────────────────────────────────────────────────
#
#  NOTE — Flow 1 (EMQX rule engine → TimescaleDB direct insert):
#  ──────────────────────────────────────────────────────────────
#  The PostgreSQL connector/action in EMQX's rule engine is an
#  ENTERPRISE-ONLY feature and is not available in emqx/emqx:5.x
#  community image. Attempting to create a pgsql connector via the
#  REST API returns: "unknown connector type".
#
#  All sensor data storage is handled by Flow 2:
#    IoT device → MQTT → FastAPI server (MQTT subscriber) → TimescaleDB
#
#  The FastAPI server (reteq-server) subscribes to iot/reteq/+/data
#  and writes all incoming readings to TimescaleDB via asyncpg.
#  No EMQX Enterprise license is required.

if __name__ == "__main__":
    wait_for_emqx()

    # Extra buffer — EMQX REST API needs a moment after node reports running
    time.sleep(5)

    _login()

    log.info("── Step 1: Creating MQTT users ──")
    create_user(SERVER_USER, SERVER_PASS, is_superuser=True)
    # Default device user — in production, provision per-device via provisioning API
    create_user("esp32-reteq-001", DEVICE_PASS)
    create_user("esp32-reteq-sim-001", DEVICE_PASS)

    log.info("✓ EMQX bootstrap complete.")
