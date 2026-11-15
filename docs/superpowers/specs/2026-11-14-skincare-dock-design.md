# Smart Skincare Dock — Prototype Design

Date: 2026-11-14
Source spec: `../References/Smart_Skincare_Dock_Metrics_and_Data_Architecture (1).docx`
Sequence diagram: `../References/mermaid-diagram (1).png`

## Intent

A demo-ready prototype for a university IoT module (DE4). One complete skincare
routine must work end to end in a live demo: the phone loads the saved routine,
the dock lights the next bottle, an NFC tap records which product was picked, and
the app records each step as completed or skipped. The resulting event history is
the dataset for the module report, so it must be trustworthy and analysable.

Success means four things:
- The "First"-priority flows and metrics from the spec work on real hardware.
- They survive a brief Wi-Fi drop with no duplicate or lost events.
- They can be exported for the report.
- The work meets the A*–A criteria of the DESE71003 coursework guide
  (`../References/SIOT_2026-27_Guide_CourseworkOutline_v1.1 (4).pdf`).

The design is not fixed. Any part can change when a better or easier option
turns up.

## Marking alignment

| Criterion (weight) | How this design addresses it |
|---|---|
| Technical set-up & DSP (40%) | Two heterogeneous sources (SHT31 dock sensor + Open-Meteo API); sampling-rate justification; filtering; resampling/alignment; lagged cross-correlation; daily-cycle decomposition; sensor–routine fusion (stage 3) |
| HW/SW integration (10%) | NFC → server → LED actuation loop, bidirectional and offline-tolerant; **dock emulator** used at design stage to predict/emulate behaviour; KiCad schematic of the full dock |
| Solution depth (20%) | Instrumented performance tests: scan-to-feedback latency, Wi-Fi-drop recovery and dedup, polling vs WebSocket overhead, scalability, security (HTTPS, API key) & privacy (stage 4) |
| Reporting (30%) | Reproducible repo: setup README, published dataset + export API, notebook regenerating every figure, test checklist results |

## Timeline (deadline 4pm, 10 Dec 2026)

- **Now:** start continuous SHT31 logging on the existing `/readings` path,
  and keep `weather_logger.py` running. This begins the week of sensor data
  without waiting for the build.
- **By about 30 Nov:** the routine loop works on hardware (stages 1–2). Use
  it daily from then on, which gives about 7 days of AM/PM routine data by
  about 7 Dec.
- **7–10 Dec:** final analysis, report and video.
- Before collecting routine data, email the module leader to confirm the
  ethics position. The guide's Safety & Ethics section asks for this. The
  user is the only participant.

## Goals (build order — each stage is demoable on its own)

1. **Data model + routine loop (server + phone + emulator).** Products,
   bottles, NFC pairing, AM/PM routine plans, sessions with plan snapshots,
   events, and the dock cue endpoint. The phone page runs a routine. The login
   screen works properly (see below). Includes `tools/dock_emulator.py`, which
   behaves like the ESP32: it polls the cue, prints the lit position, and lets
   you send taps or readings from the keyboard. Running over HTTPS (see
   Security).
2. **ESP32 firmware (MicroPython) + schematic.** SHT31 sampling with offline
   queue, PN532 NFC taps posted immediately, LED cue polling. Complete the
   KiCad schematic (ESP32-S3, SHT31, PN532, WS2812, power).
3. **Time-series analysis + "First" metrics.** See "Sensing & analysis"
   below. Routine metrics: today's scheduled products, step order guidance,
   session completion %, weekly AM/PM adherence with partial/unlogged counts,
   skip rate by step, use count per product per week, last logged use.
4. **Performance & security evaluation.** See "Evaluation" below.
5. **Barcode setup.** Kept for user experience (about 1 day of work). The
   phone reads the barcode, FastAPI checks the local catalogue and then Open
   Beauty Facts, the user confirms or edits the result, and the bottle is paired
   to an NFC tag. Manual entry is the fallback.

## Sensing & analysis (stage 3)

- **Sampling rate:** one 24 h run at 5 s, then look at the spectrum and how
  much the signal changes. Show what 5 min loses (for example, short humidity
  spikes from a shower), and pick the deployed rate based on that. If spikes
  matter, an event-triggered faster rate is allowed.
- **Cleaning:** reject physically implausible values and step changes, apply
  a rolling median/mean, and mark gaps explicitly (never interpolate across
  them).
- **Alignment and fusion:** resample the indoor (5 min) and outdoor (15 min)
  series onto a common time grid. Compute lagged cross-correlation for
  indoor vs outdoor temperature and humidity, and report the lag.
  Decompose the series into a daily cycle plus a trend.
- **Sensor ↔ routine fusion (perception):** detect humidity-rise events
  (bathroom use) and test how they relate to routine start times. Report
  the conditions products are stored in (min/max and time above
  thresholds, only while the bottle is present).
- **Delivery:** `analysis/analysis.ipynb` (pandas/scipy/matplotlib)
  regenerates every report figure from the exported data. Key results also
  appear in the phone page's Environment and Insights tabs, and in the
  existing Streamlit dashboard, which is updated to use the new schema.

## Evaluation (stage 4)

- **Latency:** tap → server receipt → phone banner, and tap → LED change.
  Timestamps are logged at each hop. Report the median and p95 over at least 30
  taps.
- **Robustness:** run the spec's Wi-Fi-drop test. Count lost events,
  duplicates and how long the system takes to recover.
- **Efficiency and scalability:** count polling requests and bytes per hour
  at 0.75 s, compare with an estimate for WebSocket push, and consider the
  ESP32's power use. Use the emulator to simulate N docks and measure server
  latency as N grows.
- **Security and privacy:** HTTPS on the LAN, API key in a header, no
  personal data in the public repo dataset. Discuss the limits: one shared
  key and no per-device credentials.

## Non-goals

- Load cell / stock estimates, camera application checks, packing lists,
  product compatibility rules, symptom timelines (all "Later" in spec).
- Ratings, expiry countdowns, inventory counts ("Next") — only if time remains
  after stage 4; the schema leaves room for them.
- Multi-user accounts, cloud hosting, native app, WebSockets (spec says start
  with polling; switching is a test result, not a starting point).
- Rewriting the Open-Meteo weather logger. It stays as it is and is used as
  the second data source.

## Anti-goals (would be a failure even if it "works")

- Treating an NFC tap as proof of use. A tap is a *selection*; only an app
  confirmation or explicit skip resolves a step.
- Editing a routine changes past results. History is always computed from the
  session's plan snapshot.
- Retries or late scans double-count or advance the wrong session.
- Losing the existing 281 readings, 161 weather readings, 4 paired products or
  29 scans in the migration.

## Constraints

- Hardware: ESP32-S3, SHT31-D (I2C 0x44), PN532 (I2C 0x24), both on I2C0
  SDA=GPIO8 SCL=GPIO9. WS2812 LEDs, not yet wired: default data pin GPIO5,
  5 bottle positions (0–4), both set in `firmware/config.py`, and the server
  reads the position count from `LED_POSITIONS` (default 5). MicroPython.
- Firmware is written fresh. The existing MicroPython files were
  single-component tests, and no combined data has been collected yet, so
  there's no existing firmware behaviour to stay compatible with beyond the
  current HTTP routes.
- Laptop-hosted FastAPI + SQLite in `skincare-iot/`; phone reaches it over LAN.
- Existing ingest routes `POST /readings`, `POST /api/scans`,
  `PUT /api/tags/{uid}` stay working (current firmware uses them).
- Single shared API key (`SKINCARE_API_KEY`), header `X-API-Key`, used by both
  ESP32 and phone. No user accounts.
- Python 3.10 venv; FastAPI 0.162, pydantic 2. No frontend build step.
- **Security:** phone browsers only allow camera access over HTTPS. So
  uvicorn serves HTTPS with a mkcert certificate that is trusted locally
  (the mkcert root is installed on the phone). The ESP32 uses HTTPS too
  where MicroPython's TLS allows it. Otherwise the ESP32 uses plain HTTP
  on a second port that only accepts dock routes, and the report discusses
  that trade-off.
- **Barcode decoding:** the native `BarcodeDetector` where the browser
  supports it, then zxing-js (CDN), then taking a photo, then typing the digits.

## Approaches considered

- **A. Extend the existing stack (chosen).** Split `server.py` into modules;
  rebuild `static/index.html` as a mobile-first vanilla-JS single page served by
  FastAPI; MicroPython firmware with outbound HTTP + polling as the spec
  describes. Simplest, matches the spec and existing code.
- B. Same backend with a React/Vite PWA. More app-like, adds a toolchain the
  module doesn't reward. Rejected.
- C. WebSocket push to phone and dock. Spec says poll first; kept as a fallback
  if the scan-to-feedback test shows polling is too slow. Rejected for now.

## Design

### Server layout (`skincare-iot/`)

```
app/
  main.py        FastAPI app, static mount, router registration
  db.py          connection, schema, migrations (PRAGMA user_version)
  auth.py        API key dependency
  models.py      pydantic request/response models
  routes/
    ingest.py    /readings, /api/readings/batch, /api/scans (legacy + routine-aware)
    catalogue.py products, bottles, tag pairing, barcode lookup
    routines.py  plans, sessions, step actions, current state
    dock.py      /api/dock/cue, device last-seen
    metrics.py   First metrics + environment summary
server.py        thin shim: `from app.main import app` (keeps `uvicorn server:app`)
tests/           pytest + FastAPI TestClient, temp DB per test
```

### Data model (SQLite, all timestamps UTC ISO-8601)

- `products` — id, barcode (TEXT, leading zeros kept), brand, name, variant,
  category, size, instructions, source, source_url, retrieved_at,
  user_overrides (JSON of user-edited field names, preserved on refresh).
- `bottles` — id, product_id, led_position, opened_on, labelled_date,
  status (`active|finished|discarded`), created_at.
- `tag_pairings` — tag_uid, bottle_id, paired_at, unpaired_at. One open pairing
  per tag. Events store the bottle resolved at capture time, so reusing a tag
  never rewrites history.
- `routine_steps` — id, routine (`AM|PM`), position, bottle_id, required,
  days (7-char weekday mask, e.g. `1111111`), timer_seconds (nullable).
- `sessions` — id (uuid), routine, local_date, started_at, ended_at,
  plan_snapshot (JSON list of steps), current_index, revision,
  outcome (`in_progress|complete|partial|abandoned`).
- `session_steps` — session_id, step_id, position, bottle_id, required,
  status (`pending|selected|completed|skipped`), started_at, selected_at,
  resolved_at. Materialised from the snapshot at start; metrics read this.
- `events` — event_id (UNIQUE, client-generated), type
  (`start|nfc_select|nfc_wrong|complete|skip|end`), event_time, received_at,
  session_id, step_id, device_id, tag_uid, bottle_id, revision, accepted (bool),
  reason. Event + its effect on the step are written in one transaction.
- `readings` — existing columns plus sample_id (UNIQUE nullable), seq,
  sampled_at, received_at, time_quality (`synced|uncertain`). Added with
  `ALTER TABLE`; old rows keep `timestamp` as both times.
- `devices` — device_id, last_seen, last_cue_revision.
- `plan_versions` — id, routine, effective_from, steps (JSON). A row is
  written every time a plan is saved (see Clarified rules).
- Legacy `products`(uid-keyed) table and `scans` are migrated: each old product
  → one product + one bottle + one open pairing; `scans` kept read-only.

### Routine state machine

1. `POST /api/sessions {routine, event_id}` → server picks steps due today
   (routine + weekday mask), snapshots them, sets step 0, revision=1. Returns
   session id, current step (product card, LED position, timer), revision.
   Refuses if a session is already in progress (returns it instead).
2. Dock tap → `POST /api/scans {uid, device_id, event_id}`. If a session is in
   progress: resolve tag → bottle; matches current step → `nfc_select`, step
   `selected`; otherwise `nfc_wrong`, step unchanged. Revision bumps either way
   so the phone sees feedback. No session → legacy behaviour (assign/use mode).
3. Phone `POST /api/sessions/{id}/steps/{step_id}/{complete|skip}
   {event_id, revision}` → 409 if the step is no longer current (taps also bump the revision, so it is not compared);
   duplicate event_id returns the original result. Advances to next step or
   ends the session (outcome `complete` if every required step completed,
   else `partial`).
4. `GET /api/sessions/current` — phone polls every ~1 s while the routine
   screen is open; includes `dock_online` (device last_seen < 5 s).
5. `GET /api/dock/cue?device_id=` — ESP32 polls every 0.5–1 s; returns
   `{revision, led_position|null, colour, expires_in_s}`; updates last_seen.
6. Sessions in progress for more than 2 h are closed as `abandoned` the next time the server checks.

Clarified rules:

- **Complete does not require a tap** (spec: "only an app confirmation or
  explicit skip advances the step"; diagram makes the scan optional). This
  keeps the demo working when the dock is offline. `session_steps.selected_at`
  records whether a matching tap preceded confirmation, so the report can split
  tap-confirmed and app-only uses. A wrong-bottle tap doesn't block Complete.
- **Late or retried taps** (spec: attach session and step "using the latest
  state the device received"). The cue response carries `session_id`,
  `step_id` and `revision`. The firmware echoes the last values it received,
  plus its own `event_time` and `time_quality`, in each scan. The server
  stores every scan, but only accepts it (`accepted=1`) when the session and
  step match the current ones. Otherwise it saves it with `accepted=0` and a
  reason (`stale_step`, `no_session`, `other_session`). The server's receipt
  time is the one used for ordering.
- **Plan history (my call).** Each save of a routine plan writes a row to
  `plan_versions` (routine, effective_from, steps JSON). Days with no session
  look up the version that was in effect that day. That way, editing the plan
  never changes past adherence or unlogged counts.
- **Repeat sessions on one day (my call).** Restarting a routine after it
  ended `partial` or `abandoned` is allowed. For adherence, a day counts as
  complete if any of its sessions completed. Skip rate keeps the spec's
  "started sessions" denominator, and the report states the number of
  repeats.
- **Seeding the migrated plan (my call).** The 4 existing products become
  AM and PM plans ordered by category: cleanser → toner → serum →
  moisturiser → sunscreen (AM only) → other. The legacy `routine` field
  decides which plans each product goes in. All steps start as required with
  no timer, and can be edited in the Plan tab.

### Phone page (`static/index.html`, plus `app.js`/`app.css` if it grows)

Tabs: **Today** (AM/PM steps due, Start), **Routine** (current product card,
step n of m, countdown timer, "recognised" / "wrong bottle" banner, Complete /
Skip, dock-offline banner), **Products** (inventory, add/edit, pair tag, LED
position, barcode scan in stage 4), **Plan** (edit AM/PM step order, required,
days, timer), **Insights** (First metrics), **Environment** (latest reading,
daily min/max, recent history).

**Login screen (required fix):** the current one forgets the key on every
reload. New behaviour: key validated against `GET /api/health/auth` before
the app shows; optional "Remember on this device" stores it in localStorage
(off = sessionStorage, which survives reloads within the tab); clear error for
wrong key vs. server unreachable vs. key not set on server; a Log out button
clears it; any 401 during use returns to the login screen with a message.

### Firmware (`firmware/`, MicroPython)

`config.py` (Wi-Fi, server URL, API key, device_id, pins, intervals),
`sht31.py`, `pn532.py` (minimal I2C driver written for this project:
SAMConfiguration + InListPassiveTarget, reading the UID only), `leds.py` (built-in
`neopixel` module), `main.py` loop running three cooperative tasks
(uasyncio): sensor every 300 s (5 s bench mode) into a bounded queue
(e.g. 500 samples) flushed via `/api/readings/batch`, dropped intervals
recorded; NFC poll → immediate POST with `device_id-boot_id-seq` event IDs and
retry; cue poll every 0.75 s → apply the cue whenever its `cue_key` changes (the light can
change without a revision bump, e.g. when a wrong-tap flash ends). Each successful poll resets the
`expires_in_s` timer, and the light is cleared only when no poll has succeeded for that long. NTP sync on boot; unsynced
samples are tagged `uncertain`.

### Metrics (definitions from the spec, computed from `session_steps`)

- Session completion = completed required ÷ required steps in that session.
- Weekly adherence (per AM/PM) = complete sessions ÷ scheduled routines that
  week; show partial and unlogged counts alongside it. Weeks start on Monday
  in Europe/London.
- Skip rate per step = explicit skips ÷ started sessions with that step
  planned; unresolved counted separately; "—" if denominator is 0.
- Use count = distinct sessions with a confirmed `complete` per product per
  week (repeat taps don't count).
- Last logged use = latest `complete` resolved_at per product.
- `GET /api/export` → CSV/JSON of events, session_steps and readings for
  the report.

### Testing

- pytest + TestClient for migration (copy of the real DB), the session state
  machine, idempotency (duplicate event_id), stale revision, wrong tag, offline
  batch upload, and each metric against the spec's worked examples (75%,
  4 of 7 = 57%, 40% skip).
- Firmware and LEDs tested by hand, using a checklist taken from the spec's "What to test first".
- The dock emulator drives end-to-end tests of the routine loop before the
  hardware is wired, and acts as the load generator in stage 4.
- Reproducibility: the README covers setup (venv, mkcert, env vars,
  flashing the firmware, running the emulator), the dataset is published in
  the repo with personal fields removed, and the notebook regenerates every
  figure.

## Left to the builder

Module boundaries within `app/`, exact JSON shapes, CSS styling (keep the
existing green/cream palette), the PN532 driver choice, LED colours and
animations, and the barcode decoder library (native `BarcodeDetector`
with a zxing-js CDN fallback).
