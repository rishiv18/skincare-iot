# Minimal SHT31-D driver: single-shot, high repeatability, no clock stretching.
# Pure logic (crc8, convert) has no hardware dependency so it is tested on the host.
import time

CMD_MEASURE = b'\x24\x00'
CMD_SOFT_RESET = b'\x30\xa2'


class SensorError(Exception):
    pass


def crc8(data):
    """Sensirion CRC-8: polynomial 0x31, init 0xFF."""
    crc = 0xFF
    for byte in data:
        crc ^= byte
        for _ in range(8):
            crc = ((crc << 1) ^ 0x31) & 0xFF if crc & 0x80 else (crc << 1) & 0xFF
    return crc


def convert(raw):
    """6 raw bytes -> (temperature_c, humidity_pct). Raises SensorError on a bad CRC."""
    if len(raw) != 6:
        raise SensorError('expected 6 bytes, got %d' % len(raw))
    if crc8(raw[0:2]) != raw[2] or crc8(raw[3:5]) != raw[5]:
        raise SensorError('CRC mismatch')
    t_raw = (raw[0] << 8) | raw[1]
    h_raw = (raw[3] << 8) | raw[4]
    temperature = -45 + 175 * t_raw / 65535
    humidity = 100 * h_raw / 65535
    return round(temperature, 2), round(min(max(humidity, 0), 100), 2)


class SHT31:
    def __init__(self, i2c, addr=0x44):
        self.i2c = i2c
        self.addr = addr

    def reset(self):
        self.i2c.writeto(self.addr, CMD_SOFT_RESET)
        time.sleep_ms(2)

    def read(self):
        try:
            self.i2c.writeto(self.addr, CMD_MEASURE)
            time.sleep_ms(20)   # high repeatability takes up to 15 ms
            raw = self.i2c.readfrom(self.addr, 6)
        except OSError as e:
            raise SensorError('I2C: %s' % e)
        return convert(raw)
