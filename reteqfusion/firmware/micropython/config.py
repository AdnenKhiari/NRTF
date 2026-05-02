# ─────────────────────────────────────────────────────────────
#  ReTeqFusion — MicroPython device config
#  Edit before deploying.  deploy.sh uploads this to the device.
# ─────────────────────────────────────────────────────────────

DEVICE_ID = "esp32-reteq-001"

# ── DHT11 ─────────────────────────────────────────────────────
DHT11_PIN         = 4       # DATA wire GPIO (+ 10 kΩ pull-up to 3.3 V)
DHT11_INTERVAL_MS = 2000    # Min 2 000 ms per DHT11 spec


# ── MQ-2 ──────────────────────────────────────────────────────
MQ2_AO_PIN      = 34        # ADC1 input-only pin — safe with WiFi active
MQ2_DO_PIN      = 35        # Digital threshold alarm (HIGH = gas detected)
MQ2_RL_KOHM     = 10.0      # Load resistance on the sensor board (kΩ)
MQ2_R0          = 0.0       # R0 baseline (Ω); 0 = uncalibrated — raw mode
MQ2_INTERVAL_MS = 1000

# ── WiFi ──────────────────────────────────────────────────────
WIFI_SSID = "REDMI Note 15 Pro+ 5G makloub"
WIFI_PASS = "adnen123456789"

# ── MQTT / EMQX  (TLS, port 8883) ─────────────────────────────
#  Real devices authenticate with their own per-device credentials
#  (same pattern as the simulator's device accounts — NOT the server
#  superuser account that the simulator uses for its own client).
MQTT_HOST      = "192.168.172.162"
MQTT_PORT      = 8883
MQTT_USER      = "esp32-reteq-001"   # provisioned by emqx/scripts/setup.py
MQTT_PASS      = "DevicePass@1"
MQTT_KEEPALIVE = 60
MQTT_QOS       = 1

# ── Timing ────────────────────────────────────────────────────
# Must be >= max(DHT11_INTERVAL_MS, MQ2_INTERVAL_MS)
PUBLISH_INTERVAL_MS = 2000

# ── Offline buffering ──────────────────────────────────────────
# Readings are persisted to flash when the broker is unreachable.
# Older readings are dropped (FIFO) once the buffer is full.
# At ~300 bytes/reading → 200 readings ≈ 60 KB of flash used.
BUFFER_MAX_READINGS = 200
