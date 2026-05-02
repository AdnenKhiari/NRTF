"""
ReTeqFusion — ESP32 MicroPython firmware v1.0
Sensors : DHT11 (temperature + humidity) · MQ-2 (combustible gas)
Mode    : WiFi + MQTT TLS → EMQX broker (port 8883)
"""

import gc
import time

from config import (
    DHT11_PIN, DHT11_INTERVAL_MS,
    MQ2_AO_PIN, MQ2_DO_PIN, MQ2_RL_KOHM, MQ2_R0,
    MQ2_INTERVAL_MS, PUBLISH_INTERVAL_MS,
)
from sensor_dht11  import SensorDHT11
from sensor_mq2    import SensorMQ2
from mqtt_client   import MQTTReTeqClient

# ── Boot banner ───────────────────────────────────────────────
print()
print("╔═══════════════════════════════════════════╗")
print("║  ReTeqFusion ESP32 MicroPython  v1.0      ║")
print("║  Sensors : DHT11 + MQ-2                   ║")
print("║  Mode    : WiFi + MQTT TLS (port 8883)    ║")
print("╚═══════════════════════════════════════════╝")

# ── Sensor init ───────────────────────────────────────────────
dht11 = SensorDHT11(DHT11_PIN)
mq2   = SensorMQ2(MQ2_AO_PIN, MQ2_DO_PIN, MQ2_RL_KOHM, MQ2_R0)

# ── Network + MQTT init ───────────────────────────────────────
mqtt = MQTTReTeqClient()
mqtt.begin()

# ── Loop state ────────────────────────────────────────────────
last_dht_ms = 0
last_mq2_ms = 0
last_pub_ms = 0
seq_id      = 0

# Safe defaults so publish never sees uninitialised data
dht_reading = {"valid": False, "temperature_c": None, "humidity_pct": None}
mq2_reading = {
    "raw_adc": 0, "voltage_v": 0.0, "rs_ohms": 0.0,
    "rs_r0_ratio": None, "gas_pct": 0.0,
    "digital_alarm": False, "calibrated": False,
}
has_dht = False
has_mq2 = False

print()
print("[MAIN] Sensor loop started.")
print("[MAIN] DHT11 {}ms  MQ-2 {}ms  publish {}ms".format(
    DHT11_INTERVAL_MS, MQ2_INTERVAL_MS, PUBLISH_INTERVAL_MS))
print()

# ── Main loop ─────────────────────────────────────────────────
while True:
    now = time.ticks_ms()

    # MQTT keepalive + incoming message drain (non-blocking)
    mqtt.loop()

    # ── DHT11 ────────────────────────────────────────────────
    if time.ticks_diff(now, last_dht_ms) >= DHT11_INTERVAL_MS:
        last_dht_ms = now
        dht_reading = dht11.read()
        has_dht     = True
        if dht_reading["valid"]:
            print("[DHT11] T={:.1f} °C   H={:.1f} %".format(
                dht_reading["temperature_c"],
                dht_reading["humidity_pct"]))
            if not SensorDHT11.is_temperature_valid(dht_reading["temperature_c"]):
                print("[DHT11] ⚠ Temperature out of valid range [-40, 85 °C]")
            if not SensorDHT11.is_humidity_valid(dht_reading["humidity_pct"]):
                print("[DHT11] ⚠ Humidity out of valid range [0, 100 %]")
        else:
            print("[DHT11] ⚠ Read failed")

    # ── MQ-2 ─────────────────────────────────────────────────
    if time.ticks_diff(now, last_mq2_ms) >= MQ2_INTERVAL_MS:
        last_mq2_ms = now
        mq2_reading = mq2.read()
        has_mq2     = True
        alarm = "  ⚡ ALARM" if mq2_reading["digital_alarm"] else ""
        print("[MQ-2]  ADC={:<4}  V={:.3f} V  gas={:.1f} %{}".format(
            mq2_reading["raw_adc"],
            mq2_reading["voltage_v"],
            mq2_reading["gas_pct"],
            alarm))

    # ── Publish (once all active sensors have at least one reading) ──
    if has_dht and has_mq2 \
            and time.ticks_diff(now, last_pub_ms) >= PUBLISH_INTERVAL_MS:
        last_pub_ms = now
        seq_id      += 1
        mqtt.publish(dht_reading, mq2_reading, seq_id)
        gc.collect()    # Keep heap tidy — MicroPython doesn't compact automatically

    time.sleep_ms(50)   # Yield — lets MQTT stack breathe between sensor polls
