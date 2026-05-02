# Firmware — ESP32 IoT Client

> **Phase 1 complete:** DHT11 + MQ-2 sensor reading with Serial logging.  
> MQTT server push is coded but commented out — enable it when ready for full test.

---

## Phase 1 — Quick Start (Serial logging only)

### 1. Install PlatformIO

```bash
# Via VSCode extension (recommended):
# Extensions → search "PlatformIO IDE" → Install

# Or via CLI:
pip install platformio
```

### 2. Wire your sensors

```
ESP32
│
├── GPIO4  (DATA) ── DHT11 pin 2  + 10kΩ pull-up to 3.3V
├── 3.3V          ── DHT11 pin 1 (VCC)
├── GND           ── DHT11 pin 4 (GND)
│
├── GPIO34 (ADC1) ── MQ-2 AO  (analog output)
├── GPIO35        ── MQ-2 DO  (digital alarm)
├── 5V  (VIN)     ── MQ-2 VCC (heater needs 5V!)
└── GND           ── MQ-2 GND
```

> ⚠ **MQ-2 runs its heater at 5V** — use the ESP32's `VIN`/`5V` pin (USB power), **not 3.3V**.  
> ⚠ **MQ-2 AO can output up to ~4V** — add a voltage divider (two 10kΩ resistors) before GPIO34 to protect the ADC.

### 3. Configure pins

Edit `include/config.h` — change `DHT11_PIN` and `MQ2_ANALOG_PIN` to match your wiring.

### 4. Flash and monitor

```bash
cd firmware/

# Build + flash
pio run --target upload

# Open serial monitor (115200 baud)
pio device monitor

# Or combined:
pio run --target upload && pio device monitor
```

### 5. Expected Serial output

```
╔═══════════════════════════════════════════╗
║    ReTeqFusion ESP32 Client  v0.1         ║
║    Sensors: DHT11 + MQ-2                  ║
╚═══════════════════════════════════════════╝

[DHT11] Data pin : GPIO4
[MQ-2]  Analog pin  : GPIO34
[MQ-2]  ⚠ Not calibrated — showing raw ADC values

┌── DHT11 ─────────────────────────────────
│  Temperature  : 24.0 °C
│  Humidity     : 58.0 %
│  Pressure     : ─ (DHT11 has no pressure sensor)
└──────────────────────────────────────────────

┌── MQ-2  ─────────────────────────────────
│  Raw ADC      : 1243 / 4095
│  Voltage      : 1.001 V
│  Gas %        : 30.4  %
│  DO Alarm     : OK
└──────────────────────────────────────────────

── JSON Preview (future MQTT payload) ──────────
{
  "device_id":     "esp32-reteq-001",
  "temperature_c": 24.0,
  "humidity_pct":  58.0,
  "pressure_hpa":  null,
  ...
}
```

---

## Phase 2 — Enable MQTT Server Push

Three steps, all marked `[MQTT ENABLE]` in the code:

1. **`platformio.ini`** — uncomment `PubSubClient` and `ArduinoJson` in `lib_deps`
2. **`include/config.h`** — fill in `WIFI_SSID`, `WIFI_PASS`, `MQTT_HOST`, `MQTT_PASS`
3. **`src/main.cpp`** — uncomment the 3 `[MQTT ENABLE]` blocks

---

## Hardware Setup

```
ESP32-S3
│
├── UART2  TX=GPIO17 RX=GPIO16  ── MH-Z19C  (CO2 NDIR sensor)
│
├── I2C    SDA=GPIO21 SCL=GPIO22
│          ├── INA226 @ 0x40   (voltage / current / power)
│          └── BME680 @ 0x76   (temperature / humidity / pressure / VOC)
│
└── Wi-Fi (internal)            ── MQTT/TLS → EMQX :8883
```

---

## Message Schema Contract

The firmware must publish exactly this JSON to `iot/reteq/{device_id}/data`:

```json
{
  "device_id":    "esp32-reteq-001",
  "timestamp":    "2026-05-02T10:30:00Z",
  "co2_ppm":      812.5,
  "voltage_v":    220.3,
  "current_a":    1.42,
  "power_w":      312.8,
  "energy_kwh":   0.0087,
  "temperature_c": 24.1,
  "humidity_pct": 58.3,
  "pressure_hpa": 1013.2,
  "voc_index":    142.0,
  "rssi_dbm":     -67,
  "seq_id":       10042,
  "buffered":     false,
  "anomaly_flag": false
}
```

**Critical:** `null` for out-of-range values. Never `-999`. Never omit fields.

---

## Expert-Level Client Best Practices

### Security

| # | Rule | Why |
|---|------|-----|
| 1 | **TLS 1.2 minimum, verify broker cert** | Pin CA cert on device — prevents MITM on the field network |
| 2 | **Unique username/password per device** | One compromised device cannot send as another |
| 3 | **Store credentials in NVS** (not flash code) | Allows field credential rotation without re-flashing |
| 4 | **Never use `clean_session=true`** | Persistent session ensures EMQX buffers QoS 1 messages during outages |
| 5 | **client_id = device_id** | Deterministic ID prevents session hijacking from duplicate connections |

### Reliability

| # | Rule | Why |
|---|------|-----|
| 6 | **QoS 1 on `/data`, QoS 0 on `/status`** | Data must not be silently dropped; status loss is acceptable |
| 7 | **Ring buffer in PSRAM (1440 entries = ~4h)** | Device never loses data during Wi-Fi or broker outages |
| 8 | **Flush buffer oldest-first on reconnect** | Preserves chronological order; mark messages with `"buffered": true` |
| 9 | **Exponential backoff + jitter on reconnect** | `delay = min(base * 2^n + rand(0,1s), 60s)` — prevents thundering herd |
| 10 | **NTP sync before first publish** | Skewed timestamps make time-series data useless for analysis |
| 11 | **Store seq_id in NVS across reboots** | seq_id must never reset — server uses it for gap detection |
| 12 | **LWT (Last Will Testament) registered on connect** | EMQX automatically fires `{"online": false}` to `/status` on ungraceful disconnect |

### Observability

| # | Rule | Why |
|---|------|-----|
| 13 | **Publish `/status` heartbeat every 30s** | `{online, heap_free, buffer_fill_pct, rssi_dbm, uptime_s}` |
| 14 | **Retain flag on `/status` topic** | New subscribers immediately know device state |
| 15 | **Include RSSI in every data payload** | Enables Grafana RF environment heatmap |
| 16 | **FreeRTOS WDT on CommTask (30s)** | Silent hang is worse than a reset — watchdog guarantees liveness |

### Performance

| # | Rule | Why |
|---|------|-----|
| 17 | **Keep-alive = 60s** | EMQX detects dead TCP within 90s. Too short = unnecessary reconnects |
| 18 | **Compact JSON (no whitespace)** | Saves bandwidth; important on metered SIM connections |
| 19 | **MQTT v5 if supported** | Message expiry, reason codes, user properties — discard stale buffered msgs |

---

## FreeRTOS Task Architecture

```
SensorTask (HIGH priority, Core 0)
  Every 10s: Read CO2, INA226, BME680
  Validate physical ranges (null if OOB)
  Z-score anomaly detection (60s window per sensor)
  Push to ring buffer (PSRAM)
  Increment seq_id (persist in NVS)

CommTask (MEDIUM priority, Core 1)
  Pop from ring buffer
  Serialize to JSON (ArduinoJSON v7)
  MQTT publish QoS 1
  On disconnect: exponential backoff reconnect
  LED: GREEN=connected, YELLOW=reconnecting, RED=error

MonitorTask (LOW priority, Core 1)
  Every 30s: publish /status heartbeat
  Feed FreeRTOS WDT
  Log heap, RSSI, buffer fill to Serial
  Check OTA endpoint (optional)
```

---

## Simulator (Python — no hardware needed)

```bash
# Install deps
pip install paho-mqtt

# Run against local docker stack
python simulator/simulate_device.py \
  --device-id   esp32-reteq-sim-001 \
  --broker      localhost \
  --port        8883 \
  --cafile      certs/ca.crt \
  --user        esp32-reteq-sim-001 \
  --pass        DevicePass@1 \
  --interval    10 \
  --anomaly-rate 0.03 \
  --gap-prob     0.01
```

The simulator publishes realistic synthetic data, injects occasional anomalies and seq_id gaps, and marks replayed messages with `"buffered": true`. It is schema-identical to real hardware.

---

## Flash Instructions (PlatformIO)

```ini
; platformio.ini
[env:esp32-s3]
platform  = espressif32
board     = esp32-s3-devkitc-1
framework = arduino
lib_deps  =
  bblanchon/ArduinoJson@^7.0.0
  knolleary/PubSubClient@^2.8
  me-no-dev/AsyncTCP@^1.1.1
  boschsensortec/BSEC Software Library@^1.8.0   ; BME680
```

```bash
pio run --target upload --upload-port /dev/ttyUSB0
```

Copy `certs/ca.crt` into firmware `data/` directory and flash filesystem:
```bash
pio run --target uploadfs
```
