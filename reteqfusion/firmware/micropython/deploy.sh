#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────
#  ReTeqFusion — MicroPython firmware deploy
#
#  Steps
#  ─────
#  1. (Optional) Erase + flash MicroPython firmware
#  2. Install umqtt.simple via mip  (if not already on device)
#  3. Upload certs/ca.crt  → /ca.crt   on device (server TLS verification)
#  4. Upload all .py files
#  5. Soft-reset; tail the REPL to see boot output
#
#  Usage
#  ─────
#  # Upload Python files only (MicroPython already flashed):
#    bash deploy.sh
#
#  # Erase + flash MicroPython first, then upload:
#    bash deploy.sh --flash path/to/ESP32_GENERIC-vX.Y.Z.bin
#
#  Download MicroPython firmware for ESP32 from:
#    https://micropython.org/download/ESP32_GENERIC/
#
#  Environment variables
#  ─────────────────────
#    PORT   serial port (default: /dev/cu.usbserial-0001)
# ─────────────────────────────────────────────────────────────
set -euo pipefail

PORT="${PORT:-/dev/cu.usbserial-0001}"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

# ── Colours ──────────────────────────────────────────────────
_g='\033[0;32m'; _r='\033[0;31m'; _b='\033[1;34m'; _n='\033[0m'
ok()   { echo -e "  ${_g}✓${_n}  $*"; }
err()  { echo -e "  ${_r}✗${_n}  $*" >&2; exit 1; }
step() { echo -e "\n${_b}──${_n} $*"; }

# ── Prereq check ─────────────────────────────────────────────
step "Checking prerequisites"

python3 -c "import mpremote" 2>/dev/null \
    || python3 -m pip install --quiet mpremote \
    || err "mpremote install failed — run: pip install mpremote"
ok "mpremote"

if [[ "${1:-}" == "--flash" ]]; then
    python3 -c "import esptool" 2>/dev/null \
        || python3 -m pip install --quiet esptool \
        || err "esptool install failed — run: pip install esptool"
    ok "esptool"
fi

# ── Optional: flash MicroPython firmware ─────────────────────
if [[ "${1:-}" == "--flash" ]]; then
    FW="${2:-}"
    [[ -z "$FW" ]]   && err "Usage: $0 --flash path/to/micropython.bin"
    [[ -f "$FW" ]]   || err "Firmware file not found: $FW"

    step "Flashing MicroPython → $PORT"
    echo "  Erasing flash..."
    python3 -m esptool --chip esp32 --port "$PORT" erase_flash

    echo "  Writing $(basename "$FW")..."
    python3 -m esptool \
        --chip esp32 --port "$PORT" --baud 921600 \
        write_flash -z 0x1000 "$FW"
    ok "MicroPython flashed"

    echo "  Waiting for device to boot..."
    sleep 4
fi

# ── Install umqtt.simple via mip ─────────────────────────────
step "Installing micropython packages on device"

# umqtt.simple is frozen into most standard ESP32 MicroPython builds
# but mip install is a no-op / upgrade if already present.
python3 -m mpremote connect "$PORT" mip install umqtt.simple \
    && ok "umqtt.simple ready" \
    || echo "  (umqtt.simple already built-in — skipping)"

# ── Upload CA certificate ─────────────────────────────────────
step "Uploading CA certificate"

CA_SRC="${REPO_ROOT}/certs/ca.crt"
[[ -f "$CA_SRC" ]] || err "CA cert not found: $CA_SRC — run: bash certs/gen-certs.sh"

python3 -m mpremote connect "$PORT" cp "$CA_SRC" :/ca.crt
ok "certs/ca.crt → /ca.crt"

# ── Upload Python files ───────────────────────────────────────
step "Uploading firmware files"

FILES=(
    config.py
    sensor_dht11.py
    sensor_mq2.py
    mqtt_client.py
    boot.py
    main.py
)

for f in "${FILES[@]}"; do
    src="${SCRIPT_DIR}/${f}"
    if [[ -f "$src" ]]; then
        python3 -m mpremote connect "$PORT" cp "$src" ":/${f}"
        ok "$f"
    else
        echo "  ── skip: $f (not found)"
    fi
done

# ── Soft-reset + tail REPL ────────────────────────────────────
step "Resetting device"
python3 -m mpremote connect "$PORT" reset

echo ""
echo -e "${_g}╔═══════════════════════════════════════════════════════╗${_n}"
echo -e "${_g}║  Deploy complete.                                     ║${_n}"
echo -e "${_g}║                                                       ║${_n}"
echo -e "${_g}║  Monitor serial output:                               ║${_n}"
echo -e "${_g}║    python3 -m mpremote connect ${PORT} repl           ║${_n}"
echo -e "${_g}║                                                       ║${_n}"
echo -e "${_g}║  Or open VS Code Serial Monitor at 115200 baud.       ║${_n}"
echo -e "${_g}╚═══════════════════════════════════════════════════════╝${_n}"
