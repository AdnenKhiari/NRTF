# boot.py — runs on every power-on, before main.py
# Kept minimal: silence IDF noise, enable GC, nothing else.
# WiFi / NTP / MQTT init happens in MQTTReTeqClient.begin() inside main.py.

import gc
import esp

esp.osdebug(None)   # silence esp-idf log spam on Serial
gc.enable()
gc.collect()        # reclaim RAM freed by the interpreter before sensors + TLS load
