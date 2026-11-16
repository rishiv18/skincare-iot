# Dock firmware settings. Secrets (Wi-Fi, API key, server address) live in
# secrets.py on the board, which is git-ignored. Copy secrets.example.py.
from secrets import WIFI_SSID, WIFI_PASSWORD, API_KEY, SERVER_BASE  # noqa: F401

DEVICE_ID = 'skincare-esp32-01'

# I2C0 bus shared by the SHT31-D (0x44) and the PN532 (0x24)
I2C_SDA = 8
I2C_SCL = 9
I2C_FREQ = 100_000
SHT31_ADDR = 0x44

# WS2812 strip (stage 2, step 3)
LED_PIN = 5
LED_COUNT = 5

# Sampling. BENCH = True samples every 5 s for testing.
BENCH = False
SAMPLE_INTERVAL_S = 5 if BENCH else 300

# Offline queue: samples held in RAM while the server can't be reached.
# 500 samples = about 41 h at 300 s. The oldest are dropped first when full.
QUEUE_MAX = 500
UPLOAD_BATCH = 50          # samples per POST (server accepts up to 500)
UPLOAD_EVERY_S = 10        # how often the uploader tries to flush
UPLOAD_BACKOFF_MAX_S = 120 # after failures: 20, 40, 80, 120 s ...
HTTP_TIMEOUT_S = 5

NTP_HOST = 'pool.ntp.org'
NTP_RETRY_S = 600          # retry NTP this often until it succeeds
