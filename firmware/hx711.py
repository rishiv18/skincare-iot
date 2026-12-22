# Minimal HX711 driver (channel A, gain 128, 10 samples/s with RATE tied low).
import time

from machine import Pin, disable_irq, enable_irq


class HX711Error(Exception):
    pass


class HX711:
    def __init__(self, dt, sck):
        self.dt = Pin(dt, Pin.IN)
        self.sck = Pin(sck, Pin.OUT, value=0)

    def ready(self):
        """DT goes low when a new conversion is waiting."""
        return self.dt.value() == 0

    def read(self):
        """Read one conversion (call only when ready()). Returns signed 24-bit counts."""
        dt, sck = self.dt, self.sck
        value = 0
        irq = disable_irq()          # SCK high for > 60 us would power the chip down
        try:
            for _ in range(24):
                sck.value(1)
                value = (value << 1) | dt.value()
                sck.value(0)
            sck.value(1)             # 25th pulse: channel A, gain 128 for the next reading
            sck.value(0)
        finally:
            enable_irq(irq)
        if value & 0x800000:
            value -= 0x1000000
        if value in (-0x800000, 0x7FFFFF):
            raise HX711Error('saturated: check load-cell wiring')
        return value

    def power_down(self):
        """SCK held high for > 60 us puts the HX711 in power-down (~1 uA)."""
        self.sck.value(1)

    def power_up(self):
        """SCK low wakes it; the first conversion is ready ~400 ms later (channel A, gain 128)."""
        self.sck.value(0)

    def read_blocking(self, timeout_ms=1000):
        start = time.ticks_ms()
        while not self.ready():
            if time.ticks_diff(time.ticks_ms(), start) > timeout_ms:
                raise HX711Error('timeout: check power, DT and SCK')
            time.sleep_ms(2)
        return self.read()

    def median(self, n=21):
        from scale import median
        return median([self.read_blocking() for _ in range(n)])
