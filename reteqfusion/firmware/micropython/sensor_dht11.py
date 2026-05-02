import dht
import machine
import time


class SensorDHT11:
    """
    DHT11 temperature + humidity reader.

    DHT11 returns integers (°C, %).  We cast to float so the JSON
    payload is consistent with the server schema and the simulator.

    Validation ranges match the server validator.py exactly:
      temperature_c : [-40, 85]
      humidity_pct  : [0, 100]
    """

    TEMP_MIN = -40.0
    TEMP_MAX =  85.0
    HUM_MIN  =   0.0
    HUM_MAX  = 100.0

    def __init__(self, pin_num):
        self._sensor = dht.DHT11(machine.Pin(pin_num))
        print("[DHT11] pin=GPIO{}  type=DHT11  (temp + humidity only)".format(pin_num))
        print("[DHT11] Ready.")

    def read(self):
        """
        Returns dict:
          valid         : bool
          temperature_c : float | None
          humidity_pct  : float | None
        """
        try:
            self._sensor.measure()
            t = float(self._sensor.temperature())
            h = float(self._sensor.humidity())
            return {"valid": True, "temperature_c": t, "humidity_pct": h}
        except OSError as e:
            print("[DHT11] ⚠ Read failed: {} — check wiring + pull-up (10 kΩ to 3.3 V)!".format(e))
            return {"valid": False, "temperature_c": None, "humidity_pct": None}

    @staticmethod
    def is_temperature_valid(v):
        return v is not None and SensorDHT11.TEMP_MIN <= v <= SensorDHT11.TEMP_MAX

    @staticmethod
    def is_humidity_valid(v):
        return v is not None and SensorDHT11.HUM_MIN <= v <= SensorDHT11.HUM_MAX
