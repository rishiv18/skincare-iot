# Skincare IoT — Smart Skincare Dock

A dock that guides a skincare routine. The phone app runs the saved AM or PM
routine, the dock lights the next bottle (WS2812 LEDs), an NFC tap records which
bottle was picked up, and the app records each step as done or skipped. An
ESP32-S3 with an SHT31-D sensor logs the temperature and humidity where the
products are stored, and Open-Meteo provides outdoor weather to compare against.

Design: `docs/superpowers/specs/2026-11-14-skincare-dock-design.md`

## Setup

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt   # includes requirements.txt
$env:SKINCARE_API_KEY = '<choose a long random key>'
```

Optional environment variables: `SKINCARE_DB` (database path, default
`skincare_data.db`) and `LED_POSITIONS` (number of bottle positions, default 5).

On first start, the server upgrades an existing `skincare_data.db` to the new
schema. It saves a copy first as `skincare_data.db.backup-v0`.

### HTTPS (phone camera and a protected API key)

```powershell
winget install FiloSottile.mkcert                # once
powershell -ExecutionPolicy Bypass -File scripts\make_certs.ps1
```

The script prints how to install the certificate authority on your phone.

## Running

```powershell
powershell -ExecutionPolicy Bypass -File scripts\run_server.ps1
```

| Port | Who uses it | Routes |
|------|-------------|--------|
| `https://<laptop-ip>:8443` | Phone app | All routes |
| `http://<laptop-ip>:8000` | ESP32 dock | Dock routes only (`/readings`, `/api/readings/batch`, `/api/scans`, `/api/dock/cue`) |

For development without certificates: `.venv\Scripts\python -m uvicorn server:app --port 8000`

### Dock emulator (no hardware needed)

```powershell
.venv\Scripts\python tools\dock_emulator.py --url http://127.0.0.1:8000 --key $env:SKINCARE_API_KEY
> tap 3D:2C:C2:01        # simulate an NFC tap
> read 21.5 54           # send a temperature/humidity reading
```

It polls the LED cue like the ESP32 does and draws the strip as `[ ][*][ ][ ][ ]  guide`.
Add `--insecure` when pointing it at the HTTPS port.

### ESP32 firmware (`firmware/`, MicroPython 1.29)

Samples the SHT31 every 300 s (`BENCH = True` in `config.py` for 5 s) into a
500-sample RAM queue and uploads it in batches to `/api/readings/batch` on the
dock port. Sampling keeps going while Wi-Fi is down. Samples carry
`device_id-boot_id-seq` IDs, so re-sent batches are deduplicated, and gaps in
`seq` mark missed intervals. Time comes from NTP: samples taken before the sync
are back-dated from the tick counter and tagged `uncertain`.

```powershell
copy firmware\secrets.example.py firmware\secrets.py   # fill in Wi-Fi, key, server
cd firmware
..\.venv\Scripts\python -m mpremote connect COM7 cp main.py config.py sht31.py sampleq.py net.py secrets.py :
..\.venv\Scripts\python -m mpremote connect COM7 reset     # then: ... repl  to watch the log
```

### Tests

```powershell
.venv\Scripts\python -m pytest
```

## API

All routes need the `X-API-Key` header.

| Route | Purpose |
|-------|---------|
| `GET /api/health/auth` | Check the key (401 wrong key, 503 no key set on the server) |
| `POST /readings`, `POST /api/readings/batch` | Sensor readings (batch: up to 500, de-duplicated by `sample_id`) |
| `GET/POST /api/products`, `PATCH /api/products/{id}` | Product records (user edits are tracked in `user_overrides`) |
| `POST /api/bottles`, `PATCH /api/bottles/{id}`, `PUT /api/bottles/{id}/tag` | Bottles, dock LED position, NFC tag pairing |
| `PUT /api/tags/{uid}` | Legacy: create or update a product by tag |
| `GET/PUT /api/routines/{AM\|PM}`, `GET /api/today` | Routine plans (every save is versioned) and today's scheduled steps |
| `POST /api/sessions`, `GET /api/sessions/current` | Start or resume a routine; current state plus whether the dock is online |
| `POST /api/sessions/{id}/steps/{step}/{complete\|skip}` | Resolve a step (needs `event_id` + `revision`; returns 409 if the step has already changed) |
| `POST /api/sessions/{id}/abandon` | End a routine early |
| `POST /api/scans`, `GET /api/scans/latest` | NFC taps (selection only — a tap never completes a step) |
| `GET /api/dock/cue?device_id=` | LED cue for the dock: `state` (`idle`/`guide`/`selected`/`wrong`/`done`) and `led_position` |

## Components

| File | Purpose |
|------|---------|
| `app/` | FastAPI server: schema and migrations (`db.py`), routine state machine (`routine.py`), routes |
| `static/` | Phone web app |
| `tools/dock_emulator.py` | Software stand-in for the ESP32 dock |
| `server.py` | Entry point (`uvicorn server:app`) |
| `weather_logger.py` | Logs outdoor weather from Open-Meteo every 15 minutes |
| `dashboard.py` | Streamlit + Plotly dashboard of indoor vs outdoor conditions |
| `export_data.py` | Exports readings to `skincare_dataset.csv` |
| `check_data.py`, `check_weather.py` | Quick inspection of the latest stored readings |
| `wifitest.py` | MicroPython Wi-Fi connectivity test for the ESP32 |

## Progress log

Updated automatically each day from the database and git history.

<!-- PROGRESS:START -->
### 2026-10-26
- **Indoor sensor (ESP32):** 17 new readings (17 total), avg 28.6 °C / 53.6 % RH
- **Outdoor weather:** 18 new readings (18 total), avg 9.7 °C / 70.7 % RH
- **Commits:** Add daily auto-commit script and .gitignore; Update skincare_data.db; inital_testing
- **Files changed today:** `scripts/daily_commit.ps1`
<!-- PROGRESS:END -->
