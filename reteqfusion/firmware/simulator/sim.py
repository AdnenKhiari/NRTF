#!/usr/bin/env python3
"""
ReTeqFusion — ESP32 Device Simulator
─────────────────────────────────────
Publishes fake sensor payloads to EMQX in the exact same format
the ESP32 firmware uses, so the full pipeline works without hardware.

Topic : iot/reteq/{device_id}/data
Format: JSON — matches firmware mqtt_client.h + server validator.py

Usage:
    python sim.py [OPTIONS]

    Options (all optional — defaults read from .env / env vars):
      --host      MQTT broker host    (MQTT_SIM_HOST,   default: localhost)
      --port      MQTT broker port    (MQTT_SIM_PORT,   default: 1883)
      --tls       Use TLS port 8883 + certs/ca.crt
      --devices   Comma-separated device IDs to simulate
                  (default: esp32-reteq-sim-001,esp32-reteq-sim-002)
      --interval  Seconds between publishes per device (default: 2.0)
      --anomaly   Probability [0–1] of injecting an anomaly reading (default: 0.05)
      --count     Stop after N publishes total (0 = run forever, default: 0)
"""

import argparse
import json
import logging
import math
import os
import random
import signal
import ssl
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import paho.mqtt.client as mqtt

# ── Logging ───────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%H:%M:%S",
)
log = logging.getLogger("sim")

# ── .env loader (lightweight — no dotenv dependency) ─────────
def _load_env(path: Path) -> None:
    if not path.exists():
        return
    with path.open() as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, val = line.partition("=")
            key = key.strip()
            val = val.strip().strip('"').strip("'")
            if key and key not in os.environ:
                os.environ[key] = val

# ── Resolve project root ───────────────────────────────────────
_HERE = Path(__file__).resolve().parent
_ROOT = _HERE.parent.parent
_load_env(_ROOT / ".env")


# ─────────────────────────────────────────────────────────────
#  Sensor data generation — realistic ranges + occasional anomalies
# ─────────────────────────────────────────────────────────────

# Simulated "ambient envelope" per device — each device has its own
# baseline so readings differ between devices, mirroring real hardware.
class DeviceState:
    def __init__(self, device_id: str) -> None:
        self.device_id  = device_id
        self.seq_id     = 0
        # Per-device baselines (mild randomisation between devices)
        self._temp_base = random.uniform(22.0, 28.0)
        self._hum_base  = random.uniform(45.0, 65.0)
        self._voc_base  = random.uniform(0.8, 1.5)
        self._gas_adc_base = random.randint(200, 600)
        self._rssi      = random.randint(-75, -40)
        # MQ-2 constants (matching firmware sensor_mq2.py)
        self._rl_ohms   = 10_000.0   # 10 kΩ load resistor
        self._r0        = random.uniform(8000.0, 15000.0)  # calibrated R0

    def next_reading(self, anomaly_prob: float = 0.05) -> dict:
        self.seq_id += 1
        t = time.time()

        # Gentle sinusoidal drift over time (mimics room thermal cycling)
        drift = math.sin(t / 300.0) * 2.0

        is_anomaly = random.random() < anomaly_prob

        if is_anomaly:
            temperature_c = self._temp_base + random.uniform(8.0, 15.0)
            humidity_pct  = max(0.0, self._hum_base - random.uniform(20.0, 35.0))
            gas_raw_adc   = random.randint(2500, 3800)
            anomaly_flag  = True
            log.warning("[%s] ⚡ Injecting anomaly reading (seq=%d)", self.device_id, self.seq_id)
        else:
            temperature_c = self._temp_base + drift + random.gauss(0, 0.3)
            humidity_pct  = self._hum_base  + drift * 0.5 + random.gauss(0, 0.8)
            gas_raw_adc   = max(0, min(4095, self._gas_adc_base + int(random.gauss(0, 30))))
            anomaly_flag  = False

        # Clamp to physical limits
        temperature_c = max(-40.0, min(85.0, temperature_c))
        humidity_pct  = max(0.0,   min(100.0, humidity_pct))

        # MQ-2 derived values (mirrors firmware sensor_mq2.py math)
        gas_voltage_v = (gas_raw_adc / 4095.0) * 3.3
        if gas_voltage_v > 0.01:
            gas_rs_ohms = ((3.3 - gas_voltage_v) / gas_voltage_v) * self._rl_ohms
        else:
            gas_rs_ohms = None
        gas_pct = round(gas_raw_adc / 4095.0 * 100.0, 1)
        gas_alarm = gas_raw_adc > 2000
        voc_index = round(gas_rs_ohms / self._r0, 3) if gas_rs_ohms is not None else None

        # Occasional RSSI fluctuation
        self._rssi = max(-90, min(-30, self._rssi + random.randint(-2, 2)))

        return {
            "device_id":     self.device_id,
            "timestamp":     datetime.now(timezone.utc).isoformat(),
            # DHT11 fields
            "temperature_c": round(temperature_c, 2),
            "humidity_pct":  round(humidity_pct, 2),
            # MQ-2 fields
            "gas_raw_adc":   gas_raw_adc,
            "gas_voltage_v": round(gas_voltage_v, 3),
            "gas_rs_ohms":   round(gas_rs_ohms, 1) if gas_rs_ohms is not None else None,
            "gas_pct":       gas_pct,
            "gas_alarm":     gas_alarm,
            "voc_index":     voc_index,
            # WiFi / metadata
            "rssi_dbm":      self._rssi,
            "seq_id":        self.seq_id,
            "buffered":      False,
            "anomaly_flag":  anomaly_flag,
        }


# ─────────────────────────────────────────────────────────────
#  MQTT publisher
# ─────────────────────────────────────────────────────────────

_STOP = False

def _sigint_handler(sig, frame):
    global _STOP
    _STOP = True
    print()  # newline after ^C

signal.signal(signal.SIGINT, _sigint_handler)
signal.signal(signal.SIGTERM, _sigint_handler)


def build_client(args: argparse.Namespace) -> mqtt.Client:
    client_id = f"reteq-sim-{random.randint(1000, 9999)}"
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, client_id=client_id)

    # The simulator connects as the server superuser so it can publish to any
    # device topic without needing individual MQTT accounts per simulated device.
    # Real ESP32 devices authenticate with their own per-device credentials instead.
    user   = os.environ.get("MQTT_SERVER_USER", "reteq-server")
    passwd = os.environ.get("MQTT_SERVER_PASS", "ServerPass@1")
    client.username_pw_set(user, passwd)

    if args.tls:
        ca_path = _ROOT / "certs" / "ca.crt"
        if not ca_path.exists():
            log.error("TLS requested but certs/ca.crt not found. Run 'make certs' first.")
            sys.exit(1)
        ctx = ssl.create_default_context(cafile=str(ca_path))
        ctx.check_hostname = False        # self-signed, no hostname in SAN
        ctx.verify_mode   = ssl.CERT_REQUIRED
        client.tls_set_context(ctx)
        log.info("TLS enabled — using %s", ca_path)

    def on_connect(client, userdata, flags, reason_code, properties):
        if reason_code == 0:
            log.info("Connected to MQTT broker at %s:%d", args.host, args.port)
        else:
            log.error("Connection refused — reason code %s", reason_code)
            sys.exit(1)

    def on_disconnect(client, userdata, disconnect_flags, reason_code, properties):
        if not _STOP:
            log.warning("Disconnected (reason=%s). Reconnecting…", reason_code)

    def on_publish(client, userdata, mid, reason_code, properties):
        pass  # suppress noise — per-publish log is done in main loop

    client.on_connect    = on_connect
    client.on_disconnect = on_disconnect
    client.on_publish    = on_publish

    return client


def run(args: argparse.Namespace) -> None:
    global _STOP
    devices = [DeviceState(d.strip()) for d in args.devices.split(",") if d.strip()]
    if not devices:
        log.error("No device IDs provided.")
        sys.exit(1)

    log.info("Simulating %d device(s): %s", len(devices), [d.device_id for d in devices])
    log.info("Interval: %.1fs | Anomaly probability: %.0f%% | Count: %s",
             args.interval, args.anomaly * 100, args.count or "∞")

    client = build_client(args)
    client.connect(args.host, args.port, keepalive=60)
    client.loop_start()

    total_published = 0

    try:
        while not _STOP:
            for device in devices:
                if _STOP:
                    break
                if args.count and total_published >= args.count:
                    _STOP = True
                    break

                payload = device.next_reading(anomaly_prob=args.anomaly)
                topic   = f"iot/reteq/{device.device_id}/data"
                msg     = json.dumps(payload, default=str)

                result = client.publish(topic, msg, qos=1)
                if result.rc == mqtt.MQTT_ERR_SUCCESS:
                    log.info("[%s] seq=%-4d  T=%.1f°C  H=%.1f%%  VOC=%.2f  RSSI=%ddBm%s",
                             device.device_id,
                             payload["seq_id"],
                             payload["temperature_c"],
                             payload["humidity_pct"],
                             payload["voc_index"] or 0.0,
                             payload["rssi_dbm"],
                             "  ⚡ANOMALY" if payload["anomaly_flag"] else "")
                    total_published += 1
                else:
                    log.warning("[%s] Publish failed (rc=%d)", device.device_id, result.rc)

            if not _STOP:
                time.sleep(args.interval)

    finally:
        client.loop_stop()
        client.disconnect()
        log.info("Simulator stopped. Total published: %d", total_published)


# ─────────────────────────────────────────────────────────────
#  CLI
# ─────────────────────────────────────────────────────────────

def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="ReTeqFusion — ESP32 device simulator",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )
    p.add_argument("--host",     default=os.environ.get("MQTT_SIM_HOST", "localhost"),
                   help="MQTT broker host (default: localhost)")
    p.add_argument("--port",     type=int,
                   default=int(os.environ.get("MQTT_SIM_PORT", "1883")),
                   help="MQTT broker port (default: 1883)")
    p.add_argument("--tls",      action="store_true",
                   default=os.environ.get("MQTT_SIM_TLS", "").lower() in ("1", "true", "yes"),
                   help="Connect via TLS on port 8883 using certs/ca.crt")
    p.add_argument("--devices",
                   default=os.environ.get(
                       "MQTT_SIM_DEVICES",
                       "esp32-reteq-sim-001,esp32-reteq-sim-002",
                   ),
                   help="Comma-separated device IDs to simulate")
    p.add_argument("--interval", type=float,
                   default=float(os.environ.get("MQTT_SIM_INTERVAL", "2.0")),
                   help="Seconds between publishes per device (default: 2.0)")
    p.add_argument("--anomaly",  type=float,
                   default=float(os.environ.get("MQTT_SIM_ANOMALY", "0.05")),
                   help="Anomaly injection probability 0–1 (default: 0.05)")
    p.add_argument("--count",    type=int,
                   default=int(os.environ.get("MQTT_SIM_COUNT", "0")),
                   help="Stop after N total publishes (0 = forever, default: 0)")
    return p.parse_args()


if __name__ == "__main__":
    run(parse_args())
