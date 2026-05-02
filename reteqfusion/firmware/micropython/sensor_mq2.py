import machine
import time

# ESP32 ADC constants
_VCC  = 3.3     # ADC reference voltage (max input after ATTN_11DB)
_MAX  = 4095    # 12-bit ADC full-scale count


def _fround(v, digits):
    """float round without importing math (saves RAM)."""
    f = 10 ** digits
    return int(v * f + 0.5) / f


class SensorMQ2:
    """
    MQ-2 combustible gas sensor (LPG, methane, smoke, H2, alcohol).

    Wiring (same as C++ config.h):
      VCC → 5 V (heater needs 5 V — use ESP32 VIN/5 V pin)
      GND → GND
      AO  → GPIO34 via voltage divider (10 kΩ + 10 kΩ) → safe up to 6.6 V input
      DO  → GPIO35 (digital threshold alarm; HIGH = gas above pot threshold)

    ADC:
      ATTN_11DB is set on init → measures 0–3.3 V range on ADC1 pins.
      Use only ADC1 pins (GPIO32–39) — ADC2 conflicts with WiFi.

    Calibration:
      Set MQ2_R0 in config.py after 24 h burn-in in clean air.
      Until calibrated (R0 = 0) the driver reports raw ADC + voltage + RS only.
      voc_index (rs_r0_ratio) will be None — the server accepts null here.
    """

    def __init__(self, ao_pin, do_pin, rl_kohm=10.0, r0=0.0):
        self._adc = machine.ADC(machine.Pin(ao_pin))
        self._adc.atten(machine.ADC.ATTN_11DB)      # 0–3.3 V range
        self._do  = machine.Pin(do_pin, machine.Pin.IN)
        self._rl  = rl_kohm * 1000.0                # Ω
        self._r0  = r0
        self._calibrated = r0 > 0.0

        print("[MQ-2]  AO=GPIO{}  DO=GPIO{}  RL={} kΩ".format(ao_pin, do_pin, rl_kohm))
        if not self._calibrated:
            print("[MQ-2]  ⚠ Not calibrated — showing raw ADC (set MQ2_R0 after 24 h burn-in)")
        else:
            print("[MQ-2]  R0 = {:.2f} Ω".format(r0))
        print("[MQ-2]  Warming up (heater stabilises in ~20 s)...")

    def read(self):
        """
        Returns dict matching the server schema fields.
        5-sample average reduces ADC noise typical on ESP32.

        Returns:
          raw_adc      : int   — 0–4095
          voltage_v    : float — V
          rs_ohms      : float — Ω (sensor resistance)
          rs_r0_ratio  : float | None  — None when uncalibrated (→ null in JSON)
          gas_pct      : float — ADC as % of full scale (rough relative indicator)
          digital_alarm: bool  — DO pin HIGH = gas above on-board threshold
          calibrated   : bool
        """
        raw = sum(self._adc.read() for _ in range(5)) // 5
        voltage = (raw / _MAX) * _VCC

        # Sensor resistance: RS = ((VCC - Vout) / Vout) * RL
        # Guard against division-by-zero when sensor is shorted or not connected
        if voltage > 0.01:
            rs = (((_VCC - voltage) / voltage) * self._rl)
        else:
            rs = float("inf")

        ratio = _fround(rs / self._r0, 3) if (self._calibrated and rs != float("inf")) else None

        return {
            "raw_adc":      raw,
            "voltage_v":    _fround(voltage, 3),
            "rs_ohms":      _fround(rs, 1) if rs != float("inf") else None,
            "rs_r0_ratio":  ratio,
            "gas_pct":      _fround(raw / _MAX * 100.0, 1),
            "digital_alarm": bool(self._do.value()),
            "calibrated":   self._calibrated,
        }
