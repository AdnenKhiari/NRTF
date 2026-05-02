"""
ReTeqFusion — MQTT TLS client for MicroPython (ESP32)

TLS approach:
  ssl.SSLContext(PROTOCOL_TLS_CLIENT)
  verify_mode    = CERT_REQUIRED  ← verifies server cert against CA
  check_hostname = False          ← self-signed cert; connecting by IP
  load_verify_locations(cafile='/ca.crt')

Auth:  per-device MQTT credentials
Topic: iot/reteq/<device_id>/data
QoS:   1

Offline buffering:
  When the broker is unreachable readings are queued in RAM and
  persisted to /buffer.jsonl on flash so they survive reboots.
  On reconnect, buffered readings are flushed (one per publish cycle)
  with "buffered": true so the server can distinguish replayed data.
  Buffer is bounded to BUFFER_MAX_READINGS; oldest are dropped when full.

Requires MicroPython 1.21+ (ssl.SSLContext + umqtt.simple).
"""

import gc
import json
import machine
import network
import ntptime
import os
import ssl
import time

from umqtt.simple import MQTTClient as _Base

from config import (
    DEVICE_ID, MQTT_HOST, MQTT_PORT, MQTT_USER, MQTT_PASS,
    MQTT_KEEPALIVE, MQTT_QOS, WIFI_SSID, WIFI_PASS,
    BUFFER_MAX_READINGS,
)

_CA_PATH     = "/ca.crt"        # uploaded by deploy.sh
_BUFFER_PATH = "/buffer.jsonl"  # one JSON object per line; survives reboots


class MQTTReTeqClient:

    def __init__(self):
        self._client     = None
        self._connected  = False
        self._ntp_synced = False
        self._wlan       = network.WLAN(network.STA_IF)
        self._buffer     = []   # list[dict] — in-memory pending readings

    # ── Public API ─────────────────────────────────────────────

    def begin(self):
        """Connect WiFi → sync NTP → restore buffer → open MQTT/TLS session."""
        self._connect_wifi()
        self._sync_ntp()
        self._load_buffer()
        self._connect_mqtt()

    def loop(self):
        """Non-blocking keepalive + incoming message drain. Call every cycle."""
        if self._client is None:
            return
        try:
            self._client.check_msg()
        except OSError as e:
            print("[MQTT] check_msg error: {} — reconnecting".format(e))
            self._connected = False
            self._connect_mqtt()

    def publish(self, dht_r, mq2_r, seq_id):
        """
        Build payload and publish.

        On success:
          - Publishes the live reading.
          - Flushes one buffered reading (oldest first) if any are pending.

        On failure:
          - Buffers the reading to flash.
          - Attempts a background reconnect (non-blocking for the main loop).

        Returns True = live publish succeeded, False = reading was buffered.
        """
        payload = self._build_payload(dht_r, mq2_r, seq_id, buffered=False)

        # Try to drain one buffered reading before the live one so the
        # server receives data in roughly-chronological order.
        if self._connected and self._buffer:
            self._flush_one()

        if self._do_publish(payload):
            self._log(payload)
            return True

        # Broker unreachable — persist locally.
        self._enqueue(payload)
        print("[BUF]  Queued seq={} ({} pending)".format(seq_id, len(self._buffer)))
        return False

    @property
    def buffer_size(self):
        return len(self._buffer)

    # ── Buffer — persistence ────────────────────────────────────

    def _load_buffer(self):
        """Read JSONL buffer from flash on startup. Silently ignores corrupt lines."""
        self._buffer = []
        try:
            with open(_BUFFER_PATH, "r") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        self._buffer.append(json.loads(line))
                    except ValueError:
                        pass  # skip corrupt line
            if self._buffer:
                print("[BUF]  Restored {} reading(s) from flash".format(len(self._buffer)))
        except OSError:
            pass  # file doesn't exist yet — normal on first boot

    def _save_buffer(self):
        """
        Atomically rewrite the JSONL buffer file.
        Writes to a temp file first then renames to avoid a corrupt file
        on power loss mid-write.
        """
        tmp = _BUFFER_PATH + ".tmp"
        try:
            if not self._buffer:
                # Delete the file entirely when buffer is empty to reclaim flash.
                try:
                    os.remove(_BUFFER_PATH)
                except OSError:
                    pass
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                return
            with open(tmp, "w") as f:
                for reading in self._buffer:
                    f.write(json.dumps(reading))
                    f.write("\n")
            os.rename(tmp, _BUFFER_PATH)
        except OSError as e:
            print("[BUF]  ⚠ Save failed: {}".format(e))

    # ── Buffer — queue management ───────────────────────────────

    def _enqueue(self, payload):
        """Add payload to buffer (mark as buffered). Drop oldest if full."""
        payload["buffered"] = True
        if len(self._buffer) >= BUFFER_MAX_READINGS:
            dropped = self._buffer.pop(0)
            print("[BUF]  ⚠ Full — dropped seq={}".format(dropped.get("seq_id")))
        self._buffer.append(payload)
        self._save_buffer()

    def _flush_one(self):
        """
        Attempt to send the oldest buffered reading.
        Removes it from the queue only on confirmed delivery.
        """
        if not self._buffer:
            return
        reading = self._buffer[0]
        if self._do_publish(reading):
            self._buffer.pop(0)
            self._save_buffer()
            print("[BUF]  Flushed seq={} ({} remaining)".format(
                reading.get("seq_id"), len(self._buffer)))

    # ── Payload builder ─────────────────────────────────────────

    def _build_payload(self, dht_r, mq2_r, seq_id, buffered=False):
        return {
            # identity
            "device_id":  DEVICE_ID,
            "timestamp":  self._iso_now(),
            # DHT11 (null on read failure)
            "temperature_c": (
                dht_r["temperature_c"]
                if dht_r.get("valid") and dht_r["temperature_c"] is not None
                else None
            ),
            "humidity_pct": (
                dht_r["humidity_pct"]
                if dht_r.get("valid") and dht_r["humidity_pct"] is not None
                else None
            ),
            # MQ-2
            "gas_raw_adc":   mq2_r.get("raw_adc"),
            "gas_voltage_v": mq2_r.get("voltage_v"),
            "gas_rs_ohms":   mq2_r.get("rs_ohms"),
            "gas_pct":       mq2_r.get("gas_pct"),
            "gas_alarm":     mq2_r.get("digital_alarm"),
            "voc_index":     mq2_r.get("rs_r0_ratio"),   # null until calibrated
            # WiFi
            "rssi_dbm": (
                self._wlan.status("rssi") if self._wlan.isconnected() else None
            ),
            # metadata
            "seq_id":       seq_id,
            "buffered":     buffered,
            "anomaly_flag": bool(mq2_r.get("digital_alarm", False)),
        }

    # ── Low-level publish ───────────────────────────────────────

    def _do_publish(self, payload):
        """Send one payload. Returns True on confirmed delivery."""
        if self._client is None:
            return False
        topic = "iot/reteq/{}/data".format(DEVICE_ID)
        try:
            self._client.publish(topic.encode(), json.dumps(payload).encode(), qos=MQTT_QOS)
            self._connected = True
            return True
        except OSError as e:
            print("[MQTT] ⚠ Publish failed: {}".format(e))
            self._connected = False
            # Non-blocking reconnect attempt; caller buffers if still failing.
            self._connect_mqtt()
            return False

    def _log(self, payload):
        print("[MQTT] seq={:<5}  T={}°C  H={}%  Gas={}%  VOC={}  RSSI={} dBm{}".format(
            payload["seq_id"],
            payload["temperature_c"],
            payload["humidity_pct"],
            payload["gas_pct"],
            payload["voc_index"],
            payload["rssi_dbm"],
            "  ⚡ ALARM" if payload["anomaly_flag"] else "",
        ))

    # ── Private: WiFi ───────────────────────────────────────────

    def _connect_wifi(self):
        self._wlan.active(True)
        if self._wlan.isconnected():
            print("[WiFi] Already connected: {}".format(self._wlan.ifconfig()[0]))
            return

        print("[WiFi] Connecting to {}...".format(WIFI_SSID))
        self._wlan.connect(WIFI_SSID, WIFI_PASS)

        deadline = time.time() + 20
        while not self._wlan.isconnected():
            if time.time() > deadline:
                print("[WiFi] ⚠ Timeout — rebooting")
                time.sleep(1)
                machine.reset()
            time.sleep(0.5)
            print(".", end="")

        ip   = self._wlan.ifconfig()[0]
        rssi = self._wlan.status("rssi")
        print("\n[WiFi] Connected: {}  RSSI: {} dBm".format(ip, rssi))

    # ── Private: NTP ────────────────────────────────────────────

    def _sync_ntp(self):
        print("[NTP]  Syncing time...", end="")
        for _ in range(3):
            try:
                ntptime.settime()
                t = time.gmtime()
                ts = "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}Z".format(*t[:6])
                print(" OK — {}".format(ts))
                self._ntp_synced = True
                return
            except Exception:
                print(".", end="")
                time.sleep(2)
        print("\n[NTP]  ⚠ Failed — timestamps will read 1970-01-01T00:00:00Z")

    # ── Private: MQTT TLS ────────────────────────────────────────

    def _make_ssl_ctx(self):
        gc.collect()
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.verify_mode    = ssl.CERT_REQUIRED
        ctx.check_hostname = False
        ctx.load_verify_locations(cafile=_CA_PATH)
        return ctx

    def _connect_mqtt(self):
        print("[MQTT] Connecting to {}:{}...".format(MQTT_HOST, MQTT_PORT))
        ssl_ctx = self._make_ssl_ctx()
        delay = 1
        while True:
            try:
                self._client = _Base(
                    client_id = DEVICE_ID,
                    server    = MQTT_HOST,
                    port      = MQTT_PORT,
                    user      = MQTT_USER,
                    password  = MQTT_PASS,
                    keepalive = MQTT_KEEPALIVE,
                    ssl       = ssl_ctx,
                )
                self._client.connect()
                self._connected = True
                print("[MQTT] Connected — broker {}:{}".format(MQTT_HOST, MQTT_PORT))
                if self._buffer:
                    print("[BUF]  {} reading(s) pending — will flush during publish cycles".format(
                        len(self._buffer)))
                return
            except Exception as e:
                print("[MQTT] Failed: {} — retry in {}s".format(e, delay))
                time.sleep(delay)
                delay = min(delay * 2, 60)

    # ── Private: timestamps ──────────────────────────────────────

    def _iso_now(self):
        """ISO-8601 UTC string, or epoch sentinel when NTP not synced."""
        if not self._ntp_synced:
            return "1970-01-01T00:00:00Z"
        t = time.gmtime()
        return "{:04d}-{:02d}-{:02d}T{:02d}:{:02d}:{:02d}Z".format(*t[:6])


