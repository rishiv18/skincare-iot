# Dock firmware settings. Secrets (Wi-Fi, API key, server address) live in
# secrets.py on the board, which is git-ignored. Copy secrets.example.py.
from secrets import WIFI_SSID, WIFI_PASSWORD, API_KEY, SERVER_BASE  # noqa: F401

DEVICE_ID = 'skincare-esp32-01'

# I2C0 bus shared by the SHT31-D (0x44) and the PN532 (0x24)
I2C_SDA = 8
I2C_SCL = 9
I2C_FREQ = 100_000
SHT31_ADDR = 0x44

# WS2812 strip (not wired yet). GPIO5 is taken by the HX711, so the LEDs move to GPIO6.
LED_PIN = 6
LED_COUNT = 5

# HX711 load cell under one bottle position (checked on the board: DT=GPIO4, SCK=GPIO5)
HX711_DT = 4
HX711_SCK = 5
SCALE_CAL_FILE = 'scale_cal.json'
WEIGHT_QUEUE_MAX = 3600    # 1 Hz samples: one hour held while offline
LIFT_G = 15                # a drop larger than this means the bottle was lifted

# PN532 NFC (I2C 0x24). Listen in short windows so the other tasks keep running.
NFC_LISTEN_MS = 150
NFC_GAP_MS = 100
NFC_REPEAT_MS = 2000       # the same tag held on the reader counts once
NFC_RETRY_S = 30           # retry finding the reader this often if it isn't answering

# Sampling. BENCH = True samples every 5 s for testing.
# 30 s (not the 300 s first planned) keeps short humidity spikes such as a shower;
# the analysis can decimate to 5 min to show what the slower rate would miss.
BENCH = False
SAMPLE_INTERVAL_S = 5 if BENCH else 30

# Offline queue: samples held in RAM while the server can't be reached.
# 2000 samples = about 16 h at 30 s. The oldest are dropped first when full.
QUEUE_MAX = 2000
# Power: 'on' (scale, NFC, Wi-Fi awake) or 'standby' (temperature only); the server chooses, see app/power.py
CPU_ON_HZ = 240_000_000
CPU_STANDBY_HZ = 80_000_000
STANDBY_FAILSAFE_S = 120   # standby with no successful upload this long: wake up (see upload_task)
# After standby the HX711's zero has moved 5-12 g (measured 2026-12-21); restore it once steady
WAKE_STEADY_N = 3          # seconds of steady 1 s medians
WAKE_STEADY_G = 0.5        # steady = within this spread
WAKE_REZERO_G = 20         # a bigger change is a bottle put on/taken off while asleep, not drift
UPLOAD_BATCH = 50          # samples per POST (server accepts up to 500)
UPLOAD_EVERY_S = 1         # weights reach the phone within ~1 s (live dosing on the weigh station)
UPLOAD_BACKOFF_MAX_S = 120 # after failures: 20, 40, 80, 120 s ...
HTTP_TIMEOUT_S = 10

NTP_HOST = 'pool.ntp.org'
NTP_RETRY_S = 60           # retry NTP this often until it succeeds
