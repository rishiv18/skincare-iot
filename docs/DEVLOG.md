# Development log — Smart Skincare Dock

A running record of how the system evolved: what changed, why, how it was checked, and what it is worth
showing in the report and video. Newest entries are at the bottom of the timeline. Every change to the
system gets an entry here (see "How to add an entry" at the end).

Related documents:
- Design spec: `docs/superpowers/specs/2026-11-14-skincare-dock-design.md`
- Stage 1 plan: `docs/superpowers/plans/2026-11-14-stage1-routine-loop.md`
- Setup, API and usage: `README.md`

---

## System at a glance (as of 2026-12-21)

```
 ESP32-S3 dock (MicroPython)                 Laptop (FastAPI + SQLite)                  Phone (web app)
 ┌──────────────────────────┐   HTTP :8000   ┌──────────────────────────────┐  HTTPS :8443 ┌───────────────┐
 │ SHT31 temp/RH  every 30 s├──────────────▶│ /api/readings   → readings     │◀────────────┤ Today/routine │
 │ HX711 load cell 10→1 Hz  ├──────────────▶│ /api/weights    → weights      │             │ Products      │
 │   lift/return detector   ├──────────────▶│ /api/usage      → usage_events │────────────▶│ Barcode scan  │
 │ PN532 NFC tag taps       ├──────────────▶│ /api/scans      → scans        │◀────────────┤ Apply camera  │
 └──────────────────────────┘               │ …/coverage      → step_coverage│             │ Live label cam│
                                            │ routine state machine          │             └───────────────┘
                                            │ weather_logger → weather_readings (Open-Meteo, 15 min)
                                            │ Open Beauty Facts: barcode API + local catalogue copy
                                            └──────────────────────────────┘
```

Data sources (heterogeneous time series for the DSP section):
| Source | Rate | Table | Notes |
|---|---|---|---|
| SHT31 in the dock (indoor temp, RH) | 1 / 30 s | `readings` | NTP-synced timestamps |
| Open-Meteo (outdoor temp, RH) | 1 / 15 min | `weather_readings` | `weather_logger.py`, fixed home location; missed slots filled by `scripts/backfill_weather.py` (`source` = live/backfill) |
| Phone positions + weather there (temp, RH, UV) | ~2-hourly + leave/arrive home | `locations` | iPhone Shortcuts over Tailscale; Open-Meteo hourly at each place |
| Load cell (weigh station) | 10 Hz sampled → 1 Hz median, uploaded every 1 s | `weights` | raw counts always stored; grams once calibrated |
| Usage events (grams used per lift) | event | `usage_events` | derived on the dock, attributed to a bottle by NFC tap |
| Product care | per bottle, on request | `bottles.expiry_date`, `products.store_*`, readings | use-by, hours outside storage range, rinse-off/leave-on |
| Hand-on-face coverage (demo) | ~15 Hz while recording | `dataset/coverage/*.csv` + `.json` | webcam + MediaPipe; per-area %, dwell, report; per-point contact + dock grams → mg/cm² and a per-spot history |
| Hand-on-face coverage (routine) | one record per face-product step | `step_coverage` | phone front camera in the Apply step; per-point contact, report, grams → mg/cm² per area, method versions |
| Routine sessions | per routine | `sessions`, `session_steps` | conditions, planned vs measured grams, waits, adherence score, skin feel / confidence |
| NFC taps / routine steps | event | `scans`, `session_steps` | routine state machine |

---

## Project timeline by phase

The dated entries below give the detail. Dates come from git commits, database timestamps and this log.

| Phase | Dates | What was built | Evidence |
|---|---|---|---|
| 1. Sensing set-up | 25 Oct – 4 Nov | ESP32 + SHT31 posting to a FastAPI/SQLite server; Open-Meteo weather logger; PN532 NFC reader brought up; first multi-tag collection test | commits 25, 26, 30 Oct; `readings` from 25 Oct; `scans` 30 Oct and 4 Nov |
| 2. Design and software foundation | 14 – 20 Nov | Design spec and Stage 1 plan; FastAPI server with versioned schema, routine state machine, dock emulator, phone app; ESP32 firmware with offline queue | commits 14–16 Nov; `readings` 16 Nov |
| 3. Weighing prototype | 29 Nov | HX711 load-cell read-out test | commit 29 Nov |
| Pause | 4 – 12 Dec | Project progress paused due to ongoing mental health challenges | — |
| 4. Hardware integration and data collection | 13 – 19 Dec | All sensors on the ESP32-S3; weigh station; routine workflow; unattended week-long collection; weather backfill | entries 13–19 Dec; continuous `readings` and `weights` |
| 5. Guided routine, camera and analysis | 20 – 21 Dec | Hand-on-face coverage tracking, guided mirror routine, photos, gestures, phase icons, report figures | entries 20–21 Dec |

---

## Timeline

### 2026-10-25/26 — Initial sensing tests
*(reconstructed from the README progress log and git commits of 25–26 Oct)*
- ESP32 + SHT31 posting indoor readings; `weather_logger.py` logging Open-Meteo outdoor weather.
- First data: 17 indoor readings (avg 28.6 °C / 53.6 % RH), 18 outdoor (avg 9.7 °C / 70.7 % RH).
- `scripts/daily_commit.ps1` and `scripts/update_progress.py` added to commit data and update the README daily.
- Helper scripts: `check_data.py`, `check_weather.py`, `export_data.py`, `dashboard.py` (Streamlit).

### 2026-10-30 — NFC reader brought up
*(reconstructed from git: commit "NFC_Success" and the `scans` table)*
- `nfc_test.py`: I2C scan on SDA=GPIO8 / SCL=GPIO9 to check the PN532 answers at 0x24.
- First tag reads stored: 6 scans of 2 tags on 30 Oct.

### 2026-11-04 — First combined collection test
*(reconstructed from the database)*
- Dock logged 264 indoor readings in one day (mean 24.7 °C / 33.3 % RH), alongside the weather logger.
- 23 NFC taps of 4 different tags recorded, testing that bottle identity could be logged with the sensor data.
- **Report:** this is the first day where two heterogeneous sources (SHT31 + NFC events) were logged together.

### 2026-11-14 — Design and Stage 1 plan
- Wrote the prototype design (`docs/superpowers/specs/...design.md`): intent, marking alignment, staged goals,
  data model, routine state machine, firmware plan, metrics, testing.
- Wrote the Stage 1 implementation plan (routine loop).
- **Report:** the "Approaches considered" and "Marking alignment" sections of the spec are ready-made material
  for the design-rationale part of the report.

### 2026-11-15 to 11-20 — Stage 1: server, routine loop, emulator, phone app
*(reconstructed: git commits 14–15 Nov; some files last modified 20 Nov)*
- FastAPI app in `app/`: config, API-key auth, SQLite schema with versioned migrations (`PRAGMA user_version`).
- Routes: sensor ingest, catalogue (products, bottles, NFC tag pairing), routine plans, sessions,
  dock cue / device liveness, health.
- Routine state machine (`app/routine.py`) with routine-aware NFC scans.
- `tools/dock_emulator.py`: software stand-in for the ESP32 — the design-stage emulation the coursework rewards.
- Phone web app (`static/`) with a working login screen.
- **Video:** the emulator is a good way to show the routine loop without hardware.

### 2026-11-16 — ESP32 logging firmware with an offline queue; dashboard fixes
*(reconstructed from git commits of 16 Nov)*
- `firmware/`: MicroPython firmware for the ESP32 with the SHT31 driver, a RAM sample queue that keeps sampling
  while Wi-Fi is down, and batch upload with sequence-numbered sample IDs so re-sent batches are deduplicated.
- `tests/test_firmware.py`: the firmware logic tested on the laptop.
- `dashboard.py`: plots by sample time, time-range filter, device liveness, lines that break at gaps.
- 78 readings logged through the new firmware on 16 Nov.

### 2026-11-29 — Load cell read-out test
*(reconstructed from git commit "loadcelltesting")*
- `loadcelltest.py`: bit-banged HX711 driver (24-bit read with interrupts disabled, 2 s timeout) to check the
  load cell and amplifier before building it into the dock.
- The pins in this test (DT=5, SCK=4) turned out to be swapped; 13 Dec uses DT=GPIO4, SCK=GPIO5.

### 2026-12-04 to 12-12 — Project paused
- Project progress paused due to ongoing mental health challenges. No development or data collection
  in this period.

### 2026-12-13 — Hardware bring-up and data collection (no LEDs)

**Goal:** the whole system working end to end without the LEDs, collecting internal and external data.

1. **Load cell added (HX711, DT=GPIO4, SCK=GPIO5)** — mounted under one bottle spot, measuring *grams used per step*.
   - `firmware/hx711.py` driver; `firmware/scale.py`: median filter, calibration (offset + counts/g, saved to
     `scale_cal.json`), and `UsageDetector`.
   - Signal processing on the dock: 10 Hz raw → **1 Hz median** (rejects spikes when the bottle is touched);
     usage detection = "weight drops by > 15 g (lift) … returns and stays within ±1.5 g for 3 samples";
     `used_g = before − after`. Lifts shorter than 3 s are ignored.
   - Server attributes each usage event to the bottle whose NFC tap happened between 60 s before the lift and
     the return (`app/routes/scale.py`).
   - `firmware/calibrate.py`: `tare()`, `span(grams)`, `check()`. **Status: not yet calibrated** — raw counts
     are being stored, grams are null until calibration.
   - Schema v2: `weights`, `usage_events` tables.
   - **Report (DSP):** median filtering choice, sampling rate justification (10 Hz is enough for hand lifts,
     1 Hz storage), event detection thresholds, attribution window.
2. **NFC (PN532 over I2C, 0x24)** sharing the I2C bus with the SHT31 (0x44) on SDA=GPIO8 / SCL=GPIO9.
   Polled with short listen windows (150 ms) so it doesn't block the other tasks. **Status:** reader detected;
   tag tap not yet tested.
3. **Firmware rewritten as asyncio tasks** (`firmware/main.py`): sensor, weight, NFC, event, upload, network.
   Events are posted immediately; weights are queued (up to 3600) and sent in batches; everything is buffered
   through Wi-Fi drops with unique IDs (`device-boot-…`) so retries can't duplicate data.
4. **Wi-Fi on the home network (ORBI20).** The router broadcasts 2.4 GHz under the same name, so the ESP32
   joins it. ESP32 Wi-Fi power saving turned off (`PM_NONE`) for reliable delivery.
   - **Problem found:** neither the ESP32 nor the phone could reach the laptop (timeouts).
     **Root cause:** the laptop's Intel AX201 adapter was not answering ARP broadcasts (power-saving offload).
     **Fix:** `scripts/lan_keepalive.py` sends a tiny UDP packet to every LAN host each minute so the router and
     devices keep the laptop's address. (Permanent fix needs admin: disable ARP offload / MIMO power save.)
   - **Report:** a good "real-world integration problem" with diagnosis and workaround.
5. **Phone access over HTTPS** (port 8443, mkcert certificate; dock stays on plain HTTP port 8000, limited to
   dock-only routes). `scripts/run_server.ps1` starts both servers, the weather logger and the LAN keep-alive;
   `scripts/lan_ip.ps1` finds the right network adapter.
6. **Barcode scanning of any skincare product.**
   - Phone photo → `POST /api/barcode/decode` (zxing-cpp, with rotation and contrast retry) →
     `GET /api/barcode/{code}` → Open Beauty Facts (fallback UPCitemdb).
   - Fills in product type (multilingual keyword guess), **typical dose** per category (e.g. serum 0.3 g,
     moisturiser 0.8 g, sunscreen 1.2 g), ingredients, image, period after opening.
   - Schema v3: product columns `ingredients`, `image_url`, `dose_g`, `dose_note`, `period_after_opening`.
   - Looked-up values don't overwrite fields the user edited by hand ("user overrides").
   - **Report:** the typical dose links to the load-cell measurement — planned vs measured grams per use.
7. **Identify products already owned from a photo of the bottle** (`app/label.py`).
   - Reads the label with **Windows OCR** (free, on the laptop) or optionally **Claude vision**
     (`SKINCARE_LABEL_READER=claude`, needs an API key).
   - Biggest text (brand and product name) is used for the search; results shown as "Is it one of these?".
   - Products page gained an "Update details" button that runs the same lookup for an existing product.
8. **Live camera with word highlighting.**
   - *Problem:* with the phone's own camera there was no feedback on whether the text could be read.
   - In-app camera (`getUserMedia`) sends small frames to `POST /api/label/ocr`, which returns each word with its
     position; the app draws boxes over the words (green = text the search will use).
   - Measured: **≈21 ms OCR per frame** on the laptop.
   - Needs the phone to trust the certificate (`/static/rootCA.crt`); otherwise falls back to the normal camera.
9. **Steadier live highlighting (word tracking).**
   - *Problem:* each frame was read independently, so words flickered and changed spelling from frame to frame.
   - `static/tracker.js`: words are tracked across frames by box overlap; shown only after 2 frames, kept for
     5 frames after they disappear (fading), positions smoothed (weight 0.45), text chosen by majority vote.
   - The steady text shown on screen is sent with the photo (`?hint=`) and searched first.
   - Tested with node (`tests/js/tracker.test.js`, run from pytest).
   - **Report:** this is a time-series filtering problem in its own right — persistence/hysteresis,
     exponential smoothing and voting, the same ideas as the sensor DSP.
10. **Closest-match lookup tolerant to misread or missing words.**
    - *Problem:* Open Beauty Facts' search needs every word to match, so one OCR error ("Moisturisng")
      returned nothing.
    - Download the Open Beauty Facts export (21 MB, ~55,000 named products) and keep a compact local index
      (`data/obf_index.json.gz`, 1.5 MB) — `app/obf_index.py`, refreshed weekly by `scripts/update_catalogue.py`.
    - Matching (rapidfuzz): find likely brands (typo-tolerant), take their products plus the closest few hundred
      overall, then score each: 70 % name words found on the label / label words explained by the name,
      30 % brand found on the label. Live online results are scored the same way.
    - Measured: ~0.15 s per lookup. Examples: "CeraVc / HYDRATNG CLEANSR" → CeraVe Hydrating Cleanser (0.98);
      "Nlvea / Soft Moisturisng Creme" → NIVEA Soft Moisturising Cream (0.88).
    - Claude vision remains an optional, paid alternative reader.
    - **Report:** compare exact keyword search vs fuzzy matching (a small table of noisy readings and results
      makes a strong evaluation figure).

11. **Label text split into brand and product name; "not in the database" handled honestly.**
    - *Problem (user photos, The Ordinary Niacinamide 10% + Zinc 1%):* the words were read correctly but every
      suggested product was wrong. Two causes:
      1. **Coverage gap:** this product isn't in Open Beauty Facts at all. Its barcode (0769915190311) is
         misfiled in Open Food Facts with the name "Ordinary" and no brand. No matching method could find it.
      2. **Unstructured text:** a label doesn't mark which text is brand, name or small print, so a stray line
         ("Niacinamide Vitamin and") was treated as key text and pulled in vitamin products.
    - *Fix:*
      - `obf_index.parse_label()` picks the brand as the known brand (from ~10,000) whose every word appears on
        the label, preferring big text and common brands. It treats rare near-spellings as typos ("cerav" →
        "CeraVe"). The product name is the biggest line that isn't the brand (bullets become "+").
      - Only the brand and name are used as key text for scoring.
      - If the best match scores below 0.75 (`label.CONFIDENT`), the phone says "Not in the product database"
        and offers "Add The Ordinary – Niacinamide 10% + Zinc 1%" first. The type comes from the name
        (active ingredients such as niacinamide or retinol now mean Serum), with its typical dose (0.3 g).
        The closest database products are still listed underneath as "none is a good match".
    - *Checked:* 145 tests (new: parser, missing-product confidence, type from name). Live run with the
      photographed reading → suggestion brand "The Ordinary", name "Niacinamide 10% + Zinc 1%", Serum,
      0.3 g, `confident=false`. CeraVe readings still match at 0.98.
    - **Report:** the limits of crowd-sourced product data are a finding in their own right. Pair the photos
      (`../productimage1.png`, `../screenimage1.png`) with the before/after behaviour. The remaining option
      is Claude vision, which reads brand and name directly and knows products missing from the databases.

12. **Claude vision switched on for label photos.**
    - *What:* `scripts/run_server.ps1` loads an optional Claude API key from the git-ignored file
      `.anthropic_key` into `ANTHROPIC_API_KEY`; with a key present, label photos are read by Claude
      (`claude-opus-5-5`, structured JSON output: brand, name, category, size, text). Startup prints which
      reader is active.
    - *Why:* Claude separates brand / product name / small print itself and recognises products that the open
      databases lack or misfile (see item 11). Its brand and name go into the same closest-match step.
    - *Resilience:* if Claude fails (bad key, no credit, no internet, rate limit), the photo is read with
      Windows OCR instead of showing an error (`label.identify`, test `test_claude_failure_falls_back_to_windows_ocr`).
    - *Checked:* key verified with a token-count call; live photo → reader `claude`, "CeraVe / HYDRATING
      CLEANSER", top match 1.0, ~10 s per photo (vs ~1 s with OCR). 146 tests passing.
    - **Report:** compare the two readers on the same set of bottles (correct product found? time? cost per
      photo?). That is a clean evaluation table: free on-device OCR + fuzzy matching vs a vision model.

13. **Auto-complete product details from the web; own bottle photo as the picture.**
    - *Problem:* for many products the databases have no ingredients, picture, size or type.
    - *What:*
      - `app/enrich.py` + `POST /api/products/enrich {brand, name, barcode?}`: Claude (`claude-opus-5-5`)
        with the server-side **web search** and **web fetch** tools finds the product (brand's own site first,
        then large retailers or INCIDecoder). It returns JSON with type, size, full INCI ingredients,
        directions, grams per use if stated, period after opening, a packshot URL and the **source URLs**.
        It is told to leave fields empty rather than guess, and to say `found=false` for an uncertain match.
        Paused server-tool turns are resumed (up to 5 times).
      - Pictures are downloaded and stored on the laptop as 800 px JPEGs (`static/product_photos/`,
        git-ignored), so they don't depend on the website. `POST /api/photos` stores the user's own bottle
        photo the same way.
      - Phone product form: an **"Auto-complete from the web"** button that lists what is missing. It fills
        **only empty fields** (never overwrites what the user typed), then shows what was filled and links
        to the sources. When a product is added from a label photo, that photo is used as the picture if no
        better one exists. Products can now have source `web`.
    - *Checked:* 151 tests (new: `tests/test_enrich.py` with Claude faked, covering the paused-turn resume,
      not-found handling, missing key, photo storage and saving a web-sourced product). Live run for The
      Ordinary Niacinamide 10% + Zinc 1%: 23 s, found on theordinary.com: Serum, 30 ml, full ingredient
      list, directions, picture stored locally (HTTP 200).
    - **Report:** a layered data pipeline (open database → local fuzzy match → web search with sources →
      user confirmation), with each layer filling gaps the previous one leaves. Cost and latency per layer
      make a good comparison table (barcode lookup < 1 s free; label OCR ~1 s free; Claude vision ~10 s;
      web auto-complete ~25 s).

14. **One "Scan product" button: barcode if visible, otherwise the label words.**
    - *Why:* two buttons ("Scan barcode", "Photo of the bottle") made the user decide the method up front. The
      system can decide from the picture itself.
    - *What:*
      - The live camera checks every frame for a barcode as well as words (`POST /api/label/ocr` now also
        returns `barcode`; zxing takes ~27 ms per frame). When a barcode is seen, the camera stops by itself,
        with no shutter press, and the product is looked up.
      - Without a barcode the words are highlighted as before and the user takes the photo.
      - `label.identify()` tries the barcode first: if a database knows it, it returns `{barcode}` (the phone
        looks it up, no Claude call). If the barcode is unknown it reads the label, and the barcode is kept
        on the "add from label" suggestion so it is saved with the product.
      - A barcode seen in the live view is passed with the photo (`?barcode=`) in case the final photo blurs it.
      - The fallback for phones without live camera access sends one photo through the same path.
      - Typing the barcode number and searching by name remain as options.
    - *Checked:* 155 tests (new: known barcode → barcode lookup without reading the label; unknown barcode →
      label reading with the barcode kept; live frame reports a barcode; barcode from the live view used when
      the photo has none). Live: barcode image → `{"barcode": "3337875597180"}` in 0.29 s; label photo → Claude
      reading as before.
    - **Report/Video:** a single adaptive input that picks the cheapest reliable signal (barcode: fast, exact,
      free; text: slower, fuzzy, may cost). Show both cases in one take in the video.

### 2026-12-13 (evening) — Routine workflow

15. **Routine workflow: automatic selection, weigh-station dosing, leave-on timers, adherence and feedback.**
    - *Source:* the FigJam board (METHOD journey: start routine → tap each product → app says how much to
      dispense → app sets timer → adherence score → short questionnaire; and the Routine Performance
      metrics: which products today, what order, which can be combined, how did I feel, adherence).
      Design choices made by the user: rules + weather (not AI) for selection; the scale as a weigh station
      for every product; the timer starts on apply and the routine waits; adherence + questionnaire now.
    - *Automatic selection* (`app/recommend.py`, `app/conditions.py`, `GET /api/today`):
      - Time of day comes from the product setting, else from rules: sunscreen and vitamin C in the morning;
        retinoids, exfoliating acids and benzoyl peroxide at night; "night"/"day" in the name.
      - Order is cleanser → toner → serum (max 2) → moisturiser → sunscreen.
      - Clashing actives are never combined in one routine and take turns: retinoid + acid, retinoid +
        vitamin C, retinoid + benzoyl peroxide, vitamin C + acid. Exfoliants rest for 48 h.
      - Moisturiser texture follows the weather: rich when cold (< 8 °C) or dry (< 45 % outdoor RH, < 35 %
        indoor RH); light when warm and humid (> 22 °C, > 65 %).
      - Sunscreen is required when the UV index is ≥ 3 or unknown (Open-Meteo daily `uv_index_max`, cached).
      - Dose is the product's own, else typical for its type. The wait is the product's setting, else parsed
        from its directions ("leave on for 2 minutes"), else 10 min for masks and 30 to 60 s absorb time
        for toners and serums.
      - Every chosen and left-out product carries its reason.
      - Routines are **automatic by default**. Saving your own plan in Plan switches that routine to manual
        (`routine_modes` table, `PUT /api/routines/{AM|PM}/mode`).
    - *Weigh station* (`app/station.py`):
      - Built from the 1 Hz weight series: a reading is stable after 3 samples within 0.6 g (the median
        is used, which rejects hand-pressure spikes when pumping).
      - Readings are grouped per bottle: a different weight after the pad has been empty (> max(5 g,
        15 %)) means a new bottle. Dispensed = first stable − latest stable for that bottle.
      - "Returned" means stable on the pad after a lift or a pump, with ≥ 0.05 g dispensed.
      - New weight batches and phone polls call `routine.auto_apply`: when the bottle comes back to the
        pad, the product is marked applied (`auto_applied=1`).
      - Firmware: `UPLOAD_EVERY_S` 10 → 1 so the phone sees grams within about a second (verified on the
        dock: one sample per second after flashing).
    - *Routine flow* (`app/routine.py`, `POST /api/sessions/{id}/steps/{step}/apply`):
      - Applying records the grams (`used_g`, `start_g`) and starts the wait (`wait_until`). The step is held
        until the wait ends; "Skip wait" completes it early and records `wait_skipped`. A step with no wait
        completes on apply.
      - Each session stores its context (mode, outdoor/indoor conditions, UV) and, at the end, its
        adherence score.
    - *Adherence* (`app/adherence.py`): 50 % required steps completed, 25 % dose accuracy
      (1 − |used − target| / target), 15 % waits kept, 10 % NFC taps on the right bottle. Parts with nothing
      to measure are dropped and the weights re-normalised.
    - *Questionnaire:* `POST /api/sessions/{id}/feedback` stores skin feel (1 to 5), confidence (1 to 5) and
      a note with the session.
    - *Phone:*
      - **Today** shows today's conditions, the chosen products with reasons and wait badges, and a
        collapsible "Not today" list with reasons.
      - **Routine** has a product photo and the reason, a **Dispense** card (target amount, live gauge and
        a status line from the scale pad), and **Applied/Skip**. Then a **Leave it on** countdown that
        completes the step by itself, or **Skip wait**.
      - **Summary** shows grams used against the target, the adherence score with its parts, and the
        questionnaire.
      - **Plan** has an Automatic view (today's choice with reasons; "Customise: make it my own plan")
        and the manual editor ("Use the automatic choice instead").
      - The product form gained **Use in** and **Leave on / wait**, and web auto-complete fills both.
    - *Also fixed:* the "Dock offline" badge. The server only counted the dock as online when it polled LED
      cues, which it no longer does without LEDs. Any upload now counts (`db.mark_seen`), with a 15 s window.
    - *Schema v4:* `products.time_of_day`, `products.leave_on_s`; `session_steps.target_g`, `reason`,
      `applied_at`, `wait_until`, `wait_skipped`, `used_g`, `start_g`, `auto_applied`; `sessions.adherence`,
      `context`, `skin_feel`, `confidence`, `feedback_note`, `feedback_at`; table `routine_modes`.
    - *Checked:* 180 tests. New: `test_recommend.py` (order, AM/PM, clashes take turns, exfoliant rest,
      weather texture, UV, doses and waits, "Other" handling, actives low in the INCI list ignored),
      `test_station.py` (lift/return, pump spikes, bottle swap, stale/uncalibrated), `test_adherence.py`,
      `test_routine_flow.py` (automatic start, scale auto-apply, wait held and skipped, waiting out the timer
      gives 100, questionnaire, manual/auto switch, product settings). Live on the real shelf at 6 °C / UV 0.25:
      the morning picked Niacinamide → Génifique Light-Pearl (vitamin C) → Hydra Zen (rich, "because it is
      cold outside") → SPF 50 (optional at low UV). The Liquid Peel was held back as an evening-only acid.
    - **Report/Video:**
      - Selection is a rule-based decision system with external (Open-Meteo, UV) and internal (SHT31
        indoor humidity) inputs. Show the reasons on screen.
      - Dosing is DSP on the load-cell series (median filter, stability band, segmentation into bottle
        sessions).
      - The sessions table now holds an analysable dataset: per routine the conditions, planned vs
        measured grams, waits kept or skipped, adherence score and self-reported skin feel. That covers
        "Am I applying the right amount?", "How can I measure adherence?" and "How did I feel after the routine?".
      - Still to do on the hardware: calibrate the load cell (grams are null until then; the phone says so
        and Applied still works) and test an NFC tap.

### 2026-12-13 (night) — UI refresh and Shelf

16. **UI refresh and the Shelf: a visual product portfolio.**
    - *Why:* before loading many products, the app should feel calmer and the product list (one long card per
      bottle, every action visible) should show the collection at a glance.
    - *Look (first pass, palette later revised; see below):*
      - Cool porcelain background (was cream) with deep teal.
      - One typeface, Instrument Sans. Screen titles and product names use its condensed width, like a bottle label.
      - Pill buttons, and icons on the bottom tabs.
      - Light and dark themes.
    - *Colour means product type* everywhere: cleanser blue, toner mint, serum amber, moisturiser rose,
      sunscreen ochre, other lilac.
    - *Shelf (was Products):*
      - Every active product is a photo tile standing on a shelf. Products with no photo get the brand's initials.
      - **Type / Brand** switch (remembered on the phone).
      - A bar at the top shows how the collection splits; tap a segment to jump to that shelf.
      - Brands are merged however they were typed: "LANCÔME", "Lancome" → "Lancôme"; "The Ordinary." → "The Ordinary".
      - All-caps names are shown in title case.
      - Tiles flag "No tag" when the NFC tag isn't paired.
      - Finished/discarded products are folded away at the bottom.
    - *Product page:* tap a tile for a large photo, brand, name, type and fact cards (use in, amount, leave-on,
      size, use within, tag). Also the directions, ingredients, dock position, and Pair tag / Edit details /
      Finished it / Discard.
    - *Add product* is its own screen from the Shelf, no longer appended under the list.
    - *Today and Plan:* each step shows the product photo, brand, wait/optional tags and the reason.
    - *Checked:* screenshots at phone size (390 × 844) in light and dark via headless Chrome; 180 tests pass.
    - *Palette revised the same night (user: "more clean and high-end; the dark green isn't right"):*
      - Monochrome stone-white `#f4f4f2` and ink `#171717`, with black pill buttons (inverted in dark mode).
      - Muted champagne `#a8875a` only for progress: dose gauge, wait timer, score ring and live camera highlights.
      - Product-type colours softened to quiet pastels.
      - The focus ring is now ink, so it stays visible on both themes.
    - **Report/Video:** show the Shelf switching Type → Brand: the same data, regrouped visually.

### 2026-12-13 (late) — Product care

17. **Product care: shelf life, storage temperature and how to apply.**
    - *Why:* the user asked whether the system stores expiry, optimum temperature and application info. It
      stored only part of it (once-opened period, opened date, directions), and routines used none of it.
    - *Shelf life* (`app/care.py`):
      - Use-by is the earlier of the **expiry date printed on the pack** (new `bottles.expiry_date`) and the
        **opened date + the once-opened period** ("12M" open-jar symbol, parsed to months).
      - A bottle with no opened date is marked opened the first time it is used in a routine.
      - Status: ok / soon (≤ 14 days) / expired / unknown.
    - *Storage temperature:*
      - Each product has a safe range: its own (`store_min_c`, `store_max_c`), else 5–25 °C for vitamin C and
        retinoids (they break down faster in heat), else 5–30 °C.
      - The dock's SHT31 sits where the products are kept, so the last 7 days of its readings (since opening)
        give the hours above/below the range and the peak temperature. Each reading counts until the next one,
        capped at 5 min, so gaps in the data are not counted as exposure.
      - Flagged after ≥ 6 h out of range in the week.
    - *Application:*
      - `application` is rinse off or leave on; `area` is face, eye area or spot.
      - Defaults: cleansers, washes and clay masks are rinse-off; "eye/yeux" in the name means eye area;
        "spot/blemish" means spot.
      - Each has a one-line instruction, shown on the routine step card.
    - *Routines* (`app/recommend.py` rule 7):
      - Expired bottles are left out with the reason.
      - "Use it up: best before …" and "stored above 25 °C for N h this week" are added to the reasons.
      - Rinse-off products are placed straight after the cleanser.
    - *App:*
      - Product page: Shelf life / Storage / How to apply, plus editable Opened on and Expiry on the pack dates.
      - Shelf tiles flag Expired, Use soon or Too warm before No tag.
      - Product form: rinse off or leave on, where, once-opened period, opened/expiry dates and storage range.
        Editing a product now keeps all its current details, and a new photo replaces the old one.
    - *Auto-complete* also fills the once-opened period, storage maximum, rinse off/leave on and area.
    - *Schema v5:* `products.store_min_c`, `store_max_c`, `application`, `area`; `bottles.expiry_date`.
    - *Checked:* 186 tests. New: `test_care.py` (open-jar period parsing, earliest use-by date, month-end, default
      ranges, exposure hours from 30 s readings, gaps, application defaults) and two flow tests (expired product
      left out, rinse-off mask placed after the cleanser, first use opens the bottle). Live: the two vitamin C
      products spent 0.7 h above 25 °C in the 3.9 h of readings so far (peak 25.8 °C).
    - **Report/Video:** storage exposure is sensor data feeding a product decision. It is the clearest example of
      the SHT31 doing more than logging. Show a product page with its storage line.

18. **Care details filled in for the products already on the shelf; eye products get their own step.**
    - *Data:*
      - Web auto-complete was run on the 7 active products.
      - Saved (only into empty fields, not marked as user overrides):
        - rinse off / leave on and area for all 7;
        - ingredients for the Rénergie SPF, Hydra Zen and Liquid Peel;
        - directions for the Liquid Peel;
        - Liquid Peel set to rinse-off and evenings.
      - No source stated a once-opened period or storage temperature, so none was guessed. Those, and the
        expiry/opened dates, must be read off the physical packs.
    - *Problem found:*
      - Génifique Yeux (an eye cream, typed Moisturiser) competed with the face moisturisers, so it was always left out.
      - Its saved dose was 0.8 g, the face-cream default.
    - *Fix* (`app/recommend.py`):
      - Products used around the eyes fill a new **Eye** step after the serums (up to 2: eye serum first, then eye
        cream), with a 30 s absorb wait and a 0.1 g dose unless the product has its own.
      - The "settle before sunscreen" wait now only applies to face moisturisers.
      - The two eye products' default doses (0.8 g, 0.3 g, never set by the user) were cleared so 0.1 g applies.
    - *Result today:*
      - AM: Niacinamide → Light-Pearl eye serum → Génifique Yeux eye cream → Hydra Zen → SPF.
      - PM: Liquid Peel (rinse-off, first) → Niacinamide → Génifique Yeux → Hydra Zen.
    - *Checked:* 188 tests (2 new: eye step order/dose, no sunscreen wait for eye cream).

### 2026-12-15 — Week-long data collection made unattended

- **Problem:** the coverage check (below) showed only about one day of data in the last 7:
  - 13 Dec: 794 dock samples (28 % of a full day) and 46 weather polls (48 %);
  - 14 Dec: 3 dock samples and 1 weather poll.
  - The server only ran while a terminal or Claude Code session kept it alive. Claude Code twice stopped it
    when the laptop ran low on memory. The dock's 16 h offline queue can't cover gaps that long.
- **Changes:**
  - `scripts/run_server.ps1` now supervises its four parts (app :8443, dock :8000, weather logger, LAN
    keep-alive). Every 15 s it restarts any that stopped, and logs it to `collector.log`.
  - `scripts/install_collector.ps1` (new) registers a Windows scheduled task, "Skincare Dock collector".
    - It runs the server hidden at every logon (30 s delay for Wi-Fi), with no time limit, on battery too.
    - It is independent of any terminal.
    - `-Remove` uninstalls it. `scripts/stop_collector.ps1` stops a running stack before a manual restart.
  - `app/dataset.py` (new) holds the logic for both scripts below.
  - `scripts/collection_status.py` (new) reports completeness. For each UTC day it shows dock samples and
    weather polls as a % of expected (1 per 30 s, 1 per 15 min). It also lists the gaps (> 5 min dock,
    > 40 min weather) and whether each source is collecting now. Exit code 1 when a source has gone quiet.
  - `export_data.py` now writes the coursework dataset to `dataset/`, which is committed with the repo:
    - `dock_readings.csv`;
    - `weather_readings.csv`;
    - `combined_15min.csv`: both sources on one 15-minute grid.
- **Checked:**
  - 192 tests (4 new in `tests/test_dataset.py`: full-day coverage and gaps, missing tables, 15-min export, queued samples).
  - The status script was run on the real database.
  - The export wrote 1,156 dock rows, 212 weather rows and 211 combined slots.
- **Started (15 Dec, 01:21 UTC):** the task was installed and all four parts came up. The dock then uploaded
  2.7 h of samples it had queued since 22:40 (the server's last stop), so that gap closed with no loss. This is
  evidence that the offline queue works.
  - *Bug found:* those queued samples all arrived within 1.5 min. The `timestamp` column is the server's
    receive time, so 321 samples shared 10 timestamps. Their measured times were intact in `sampled_at`,
    which the rest of the app already uses.
  - *Fix:* `app/dataset.py` uses `sampled_at`, falling back to `timestamp` for old single-reading uploads.
    One more test covers this.
  - The re-export gave 1,478 dock rows, 213 weather rows and 222 combined slots.
- **Deadline extended to the end of 21 Dec.** The plan is to collect until the evening of 20 Dec (about 5½
  continuous days, plus the partial 13 Dec), then export and analyse.
- **Report/video:**
  - The coverage table is the evidence for "about a week of data".
  - Restarts in `collector.log` show the pipeline recovering on its own (reliability).
  - Gaps are reported honestly, not hidden.

### 2026-12-15 — Weather follows the phone

- **Question:** does the weather data follow the user's location? **No.** `weather_logger.py` and the
  routine's conditions (`app/conditions.py`) both used fixed home coordinates (Harrow, 51.58, −0.34).
- **Constraint:** the phone app is only reachable on home Wi-Fi, and browsers can't track location in the
  background. The user chose **Tailscale + an iPhone Shortcuts automation** over logging only when the app
  is opened, or importing Google Timeline afterwards.
- **Changes:**
  - **Schema v6:** a new `locations` table holds time, position, accuracy, km from home, and the Open-Meteo
    temperature, RH and UV at that place and hour.
  - `app/places.py` (new):
    - Haversine distance from home.
    - The hourly weather lookup works for past hours, so positions saved while Open-Meteo was unreachable
      are filled in on a later upload.
    - Day exposure: hours out (from gaps between positions, at most 2 h each), coldest, driest, strongest UV.
  - `POST/GET /api/locations` (new). It is also allowed on the plain-HTTP dock port, which the iPhone reaches
    over Tailscale (WireGuard-encrypted), so no certificate is needed.
  - `app/conditions.py`:
    - "Outside" is the weather where the phone is when a position less than 3 h old is more than 1 km from
      home. Otherwise it is the home logger.
    - The UV forecast uses that place (cached per day and ~10 km square).
    - Today's exposure is added.
  - `app/recommend.py`, rule 8, applies in the evening only:
    - a day out in < 8 °C or < 45 % RH asks for a richer moisturiser;
    - UV ≥ 6 met while out leaves exfoliating acids and retinoids out that night, with the reason shown.
  - **Today screen:** shows "Outside (16 km from home) …" and a second line with the day out ("Out today 6 h,
    up to 16 km · coldest 4 °C · …"). Cache v16.
  - **Dataset:** `export_data.py` adds `locations.csv`, with coordinates rounded to 2 dp (~1 km) for privacy.
    `collection_status.py` counts positions per day.
  - `docs/LOCATION_SETUP.md` (new): step-by-step Tailscale and Shortcuts setup (Log location shortcut;
    automations every 2 h, 08:00–20:00, plus Leave/Arrive home).
- **Kept as it was:** the home weather logger is unchanged. It stays a continuous, fixed-place outdoor series
  for the indoor-vs-outdoor analysis. Moving it with the phone would mix places in one series.
- **Checked:**
  - 200 tests (8 new in `tests/test_locations.py`; the dock-port test now also covers `/api/locations`).
  - The live Open-Meteo lookup returned the hourly temperature, RH and UV for now, 2 days ago, and another
    city.
  - The collector was restarted: DB migrated to v6 (backup `skincare_data.db.backup-v5`), the routes
    answered, and at home the conditions still read "home".
- **Set up with the user (15 Dec):**
  - Tailscale: the laptop was signed in with `tailscale login`, because the tray icon was hidden. Both
    devices are on one tailnet; the iPhone is reachable in 6 ms.
  - The first shortcut runs showed only a checkmark, because Shortcuts hides the server's reply. Nothing
    was saved.
  - *Fix:* every `POST /api/locations` is now logged to `locations_requests.log`, next to the DB (git-ignored).
    Each entry has the status, the body, and how the API key differs (missing, extra spaces, length, first
    differing character), never the key itself.
  - The log showed a 401: the header row's value was empty. Once filled in, the reply was 200. The first
    position was saved with 12.4 °C, 86 % RH and UV 0.
  - *Problem:* that position was 2.1 km from "home", because home was the weather logger's Harrow point.
    At home the system would have counted as out (> 1 km).
  - *Fix:* home is read from the git-ignored `.home` file ("lat,lon", 3 dp ≈ 100 m), so the exact address
    stays out of the public repo. It was set from the phone's position with the user at home. The stored
    distance was recomputed to 0.05 km. Tests pin their own home in `conftest.py`.
- **Still to do (user):** the automations (every 2 h, 08:00–20:00, plus Leave/Arrive home).
- **Report/video:**
  - A third, irregularly sampled, user-carried time series. The weather is re-sampled at each position,
    which contrasts with the fixed 30 s and 15 min series.
  - The video could show a day out changing the evening routine.

### 2026-12-17 — Collection check: dock silent, laptop slept

- **Found** (`scripts/collection_status.py`):
  - No dock samples since 15 Dec 01:57 UTC (about 56 h).
  - Weather polls stopped from 16 Dec 18:32 to 17 Dec 03:02, and again until 09:47.
- **Causes:**
  - **Weather gaps:** the lid was closed at 18:44, which put the laptop into Modern Standby (Kernel-Power
    events 506/507, reason "Lid"). Nothing runs while it sleeps.
  - **Dock server:** on 17 Dec the dock's uvicorn process (port 8000) was still alive, but nothing was
    listening on the port. It last answered at 02:20 on 15 Dec, and exactly when it stopped isn't logged. The supervisor only restarted parts whose process had *exited*, so it never
    noticed.
  - **The dock itself:** it started posting again within a minute of the restart (09:55). Its first sample
    is from 09:53, so its RAM queue had been lost (it had restarted), and no 15–17 Dec samples came back.
  - **Phone positions:** none were saved on 16 Dec, because port 8000 was down. Shortcuts doesn't retry.
- **Changes (`scripts/run_server.ps1`):**
  - The two web servers are also checked by connecting to their port (from 2 min after start). Four failed
    checks in a row (about 1 min) restart that server, and the restart is logged to `collector.log`.
  - Parts are stopped with `taskkill /T`, which also ends the child `python.exe` that the venv launcher
    starts and that holds the port.
- **Checked:**
  - The script parses.
  - The port check reads 8000 and 8443 as up and an unused port as down.
  - Restarted the collector: both ports listening, and the weather logger saved a poll straight away.
- **Data impact:**
  - The dock gap from 15 Dec 02:00 to 17 Dec 09:53 is lost, as are the phone positions for 16 Dec.
  - These gaps stay in the dataset and are reported, not filled.
- **Report/video:**
  - A real failure mode of unattended collection: the host sleeping, and a server that is alive but not
    serving.
  - Liveness checks need to test the service itself, not just the process.

### 2026-12-19 — Weather gaps filled from Open-Meteo history; lid no longer sleeps the laptop

- **Found** (`collection_status.py`, 21:45):
  - The dock was 96–98 % complete on 18–19 Dec. Its queue covered the laptop's sleeps.
  - Weather had a 15 h hole (18 Dec 21:38 to 19 Dec 12:35), and 19 Dec was 10 % complete.
  - The laptop slept whenever the lid was shut (18 Dec 21:41 to 19 Dec 12:24, and 14:09 to 21:42).
  - The new port check worked: `collector.log` shows the dock server restarted at 12:27 and 21:08, each
    after it stopped answering.
- **Changes:**
  - **Lid close on mains power is set to "Do nothing"** (`powercfg LIDACTION` AC = 0). On battery it still
    sleeps. To undo: `powercfg /setacvalueindex SCHEME_CURRENT SUB_BUTTONS LIDACTION 1`.
  - **`app/weather_backfill.py` + `scripts/backfill_weather.py` (new):**
    - Every empty 15-min slot is filled from Open-Meteo's `minutely_15` history (`past_days`), the same grid
      the live logger polls.
    - Filled rows get `weather_readings.source = 'backfill'`; live polls are `'live'` (new column, default
      'live').
    - It is safe to re-run, and the DB is copied to `skincare_data.db.backup-before-backfill` first.
  - **Dataset:** `weather_readings.csv` has a `source` column, and `combined_15min.csv` has
    `outdoor_source`.
- **Checked:**
  - 3 new tests: only empty slots are filled, re-running adds nothing, and the export carries the source.
    203 passing.
  - Real run from 13 Dec: 366 slots filled, none without history. Weather is now 100 % for 13–19 Dec.
  - **Accuracy check:** on the 298 slots that have both a live poll and history, history differs by
    **0.43 °C and 3.3 % RH** on average. A live poll is Open-Meteo's "current" value, which is
    forecast-based. History is the later, corrected value.
- **Report/video:**
  - Be open that 366 of about 670 outdoor values for the week are backfilled, and say how.
  - The 0.43 °C / 3.3 % RH difference is a measured error bound for that choice.
  - The dock series is *not* backfilled. Its 15–17 Dec gap stays, because real indoor readings can't be
    recreated.

### 2026-12-20 — Scale: automatic zero, and zero/calibrate from the app

- **Question (user):** if the dock goes in a skincare bag, does the load cell need calibrating every time?
  **No.** There are two numbers:
  - **counts per gram (span):** set once per load cell with a known mass, like a factory calibration.
  - **offset (zero):** this drifts with temperature, knocks and creep. It is what a kitchen scale's zero
    button resets.
  - A dose is *before − after* a lift, so the offset cancels. Drift only affects the bottle's absolute weight.
- **Problem:** until now, zeroing or calibrating meant running `calibrate.py` from the laptop over USB.
  That doesn't work for a dock that travels.
- **Changes:**
  - **Firmware `scale.py`, `AutoZero`:** automatic zero tracking, as kitchen scales do.
    - When the empty pad reads within 3 g of zero and stays within 1 g for 10 s, the zero moves to the
      reading (only for shifts of at least 0.3 g).
    - It never runs mid-lift, which would add the shift to the dose, or with a bottle on the pad, which
      reads far from zero.
    - Each move is saved to `scale_cal.json` and reported.
  - **Firmware `scale.py`, `CalibrationJob`:** a zero or span request from the app.
    - It waits for 5 steady one-second readings (within 1 g, or a wide raw band before calibration), with a
      20 s timeout.
    - It refuses a span with no mass on the pad, or one sent before the first zero.
    - Usage detection pauses during a job and restarts afterwards, because the old baseline is in old units.
  - **Firmware `main.py`:** the request arrives in the reply to the dock's weights upload (about every
    second), so the dock needs no new polling. The result is POSTed to `/api/scale/report` via the retried
    event queue.
  - **Server (schema v7, `scale_log` table):**
    - `POST /api/scale/zero` and `POST /api/scale/calibrate {grams}` are on the app port only.
    - `GET /api/scale/requests/{id}` and `GET /api/scale/log` read the results.
    - `POST /api/scale/report` is on the dock port; automatic-zero moves are logged there too.
    - A request is repeated in each weights reply until its report arrives (the dock skips an id it has
      done). It is dropped after 120 s, because the pad may have changed, and a newer request replaces an
      older one.
  - **App (Today → Scale card):** "Set up the scale" (open while uncalibrated) has a **Zero** button, a
    **Known mass (g)** field and a **Calibrate** button. Each shows the dock's answer. Cache v17.
- **Checked:**
  - 212 tests (9 new):
    - auto-zero corrects drift, and leaves a bottle, a lift, noise and an already-zero pad alone;
    - zero and a 206 g span on steady readings;
    - refusals (no mass, never steady, span before zero);
    - the route round trip, replacement, expiry, auto-zero logging, and the dock-port rules.
  - Live: the firmware was copied to the dock (COM8) and the dock reset; it reconnected and resumed
    uploading.
  - A deliberately invalid calibrate request (before any zero) went app → server → dock → server in under
    a second, and was refused with "Zero the empty scale first". The round trip works without changing
    anything.
- **Report/video:**
  - Design point: separate a once-only *span* from a drifting *zero*, and track the zero automatically.
  - The dose measure is differential, so it doesn't depend on the zero at all.
  - The `scale_log` table records every zero move, so drift can be plotted against the dock's temperature.

### 2026-12-20 — Hand-on-face coverage tracker (stand-alone laptop demo)

- **Why:** the routine should know whether a product was actually spread over the face, not just dispensed.
  Most products are clear once on the skin, so the camera can't see the product itself; instead it tracks
  where the **fingertips** go over the face. Built first as a stand-alone laptop demo for the video, so the
  live data collector is not touched the day before the deadline (design:
  `docs/superpowers/specs/2026-12-20-coverage-tracker-design.md`).
- **What:** `coverage/`, its own server on `http://localhost:8600` (`python coverage/setup.py` once, then
  `python coverage/serve.py`).
  - MediaPipe Tasks Vision 1.5.0 in the browser: Face Landmarker (478 points) and Hand Landmarker (2 hands).
    The library and models are downloaded once into `coverage/vendor` and `coverage/models` (gitignored), so it
    runs offline. Frames never leave the browser; no images are saved.
  - `coverage.js`: five areas (forehead, left cheek, right cheek, nose, chin; 84 face-mesh points). A point is
    covered once an index, middle or ring fingertip comes within 0.12 face widths of it (face width = landmarks
    234–454, so it scales with distance). Area % = covered points / area points; coverage is cumulative.
    Dwell time per area (zero-order hold between frames), hands on the face, and the most-touched area are also
    tracked. The last face is held for 0.5 s when the hand hides it.
  - Page: mirrored webcam with area outlines filling in, covered points lit, fingertip rings; total and per-area
    % with dwell seconds; a 60 s chart of coverage with hands-on-face shaded. Record (or Space) starts from zero;
    Stop saves `dataset/coverage/coverage_<YYYYmmdd-HHMMSS>.csv` (~15 rows/s: t_s, face_found, hands_on_face,
    active, total, each area %) and a `.json` summary.
  - `serve.py`: stdlib only, binds 127.0.0.1, validates the session (name pattern, non-empty rows, size caps)
    and never overwrites a file.
- **Checked:** 220 tests (8 new: coverage logic via node — no face, touch covers, cumulative, radius scales
  with face size, dwell, dropout hold, reset, aspect; session saver — files, bad payloads, no overwrite).
  Headless Chrome with a fake camera: page, WASM and both models load and the trackers run ("Face the
  camera"). Not yet checked with a real face: first live run is the user's.
- **Limitations (for the report):** 2-D only — a fingertip hovering just in front of the face counts as
  touching; landmark sets are hand-picked; coverage says where fingers went, not how much product is there.
- **Report/video:** shows the camera sensing next to the load cell: a second, higher-rate time series
  (~15 Hz) per routine; coverage curves rise like a saturating step and dwell shows which areas get missed.

### 2026-12-20 — Coverage tracker: cheeks filled too easily (tuned from the first live test)

- **Problem (user's screen recording, `FacialTrackingTest/`, 36 s):** the cheeks filled almost at once —
  the left cheek reached 93 % with 0.1 s of touching, and every area hit 88–100 % in about 20 s of light dabs.
- **Causes, from the frames:**
  - The hand-picked cheek areas were small patches (15 points) in the middle of each cheek, not the cheek.
  - The touch radius (0.12 face widths) was about half a patch across, so three fingertips covered most of it
    in one frame.
  - Fingers pinching the serum dropper beside the cheek nearly counted as applying.
- **Changes (`coverage/coverage.js`):**
  - Areas now come from MediaPipe's canonical face model (`coverage/make_regions.py`): every mesh point is
    classified by its position on the average face (eyes, lips, brows and the strip under the nose skipped).
    Forehead 20, each cheek 40 (whole cheek down to the jaw), nose 112, chin 40 points. Mesh topology is fixed,
    so the table is valid for any tracked face.
  - Touch radius 0.05 face widths (≈ the mesh spacing on the cheek, so no gaps).
  - A point counts only after it was touched in 3 frames (≈0.1 s): a brush past doesn't count.
  - Fingertips within 0.07 face widths of the thumb tip are holding something and are ignored (ring dimmed).
  - Total = mean of the five area %s, so the densely meshed nose doesn't outweigh the cheeks.
  - Covered skin is drawn as soft gold discs (like cream) instead of convex-hull outlines, which over the curved
    forehead band covered the brows.
- **Checked:** coverage tests updated and extended (single brush doesn't cover; pinched fingers ignored; total
  is the mean). Replayed the user's recording as a fake camera in headless Chrome (cropped, un-mirrored):
  the same dabs now give forehead 5 %, cheeks 28 % / 53 %, nose 71 %, chin 58 % (was 88–100 %), with the gold
  paint where the fingers actually went. Headless ran at ~10 frames/s, so live (30 frames/s) is a bit looser.
  220 tests passing.
- **Report/video:** a tuning loop driven by recorded footage — a good example of choosing a threshold from
  data (radius vs mesh spacing, a minimum dwell as a debounce, a pinch gate to reject a confounder).

### 2026-12-20 — Coverage tracker: drinking a glass of water counted as applying

- **Problem (user's second recording, 13 s):** drinking from a glass before starting filled 12 % of the face
  (forehead, left cheek, nose). The glass and the hand round it are *in front of* the face; in 2-D the
  fingertips land on the cheek and forehead.
- **Measured before choosing a rule** (both recordings replayed through headless Chrome with `?debug`, which
  logs per-hand metrics): hand size in the image (wrist → middle knuckle / face width) was 0.50–0.71 while
  holding the glass vs mostly 0.31–0.54 while applying (palm-to-camera forehead touches reach 0.58); finger bend
  (3-D world landmarks, MCP→PIP→DIP→tip) overlapped; fingertip speed relative to the face overlapped
  (landmark jitter ≈ real rubbing speed).
  Candidate rules on the touching frames:

  | Rule | Glass frames kept | Applying frames kept |
  |---|---|---|
  | size > 0.50 | 2 % | 84 % |
  | size > 0.55 | 34 % | 98 % |
  | index/middle bend > 55° | 2 % | 69 % |
  | **size > 0.47 and index/middle bend > 50°** | **0 %** | **95 %** |

- **Changes (`coverage/coverage.js`, `app.js`, `serve.py`):**
  - A hand that looks big (in front of the face) **and** grips (index or middle finger bent > 50°) is
    "holding something": its fingertips are ignored and its rings are dimmed; the hint says
    "Holding something: not counted". New CSV column `hands_holding`.
  - Coverage and dwell only accumulate **while recording** (`counting`); outside it, touches are shown but not
    counted. In the full system this window is the apply step, opened when the load cell sees a dose —
    unrelated touches (drinking, scratching) outside a step can't count at all.
- **Checked:** new tests (bend maths; big+gripping ignored; big+straight and small+curled still count; not
  counting adds no coverage or dwell); 220 passing. Replays with recording on: drinking clip **0 %** (77 frames
  flagged holding, 0 on the face); applying clip 41 % (was 44 %) — the gate also caught the ~5 s holding the
  serum dropper in front of the face, and rejected ~6 applying frames (palm-to-camera forehead touch).
- **Limitations:** thresholds from two short recordings of one person; a big flat hand held in front of the
  face without gripping would still count.
- **Report/video:** a confounder found in real use, features measured on recorded data, a rule chosen from a
  small confusion table — plus context gating (only count inside the apply step) as sensor fusion with the
  load cell.

### 2026-12-20 — Coverage tracker: analysis of a full serum application (no behaviour change yet)

- **Data:** user's 96 s screen recording of a real serum application (`FacialTrackingTest/Recording
  2026-12-20 150215.mp4`) and its saved session `dataset/coverage/coverage_20261220-150115.csv` (54 s).
  Replayed through headless Chrome with `?debug`, which now also logs per-frame inference time, thumb–index
  distance and hand-to-mouth distance (debug only).
- **Findings:**
  - Lag: the live loop ran at ~11 frames/s (median 87 ms between rows, up to 180 ms). Per frame the face
    model took ~15 ms and the hand model ~31 ms (headless, CPU); with the screen recorder running, less.
  - Session result: forehead 0 %, nose 46 %, cheeks 88 %, chin 93 % — the forehead (under the fringe) and the
    nose were genuinely under-covered.
  - False "holding": a flat palm pressing serum into the cheek was rejected (hand size measured 0.9–1.2 face
    widths). Cause: face width (cheek edge to cheek edge) shrinks when the head turns, inflating hand size.
    Applying frames near the chin with bent fingers (size ≈ 0.5, bend 40–60°) were also rejected.
  - Correct "holding": the serum dropper (thumb–index 0.01–0.12 face widths) and rubbing serum between the
    hands at chest height.
  - The dropper tip touched the skin twice (hygiene: contaminates the bottle).
- **Literature (PubMed):** the eyelid/periorbital region is disproportionately missed in sunscreen application
  (median 14 % missed vs 7 % rest of face; medial canthus still missed after instruction) — Pratt et al. 2017,
  doi:10.1371/journal.pone.0185297; worse with SPF moisturiser (eyelids 20.9 % missed) — Lourenco et al. 2019,
  doi:10.1371/journal.pone.0212548; applied amounts far below the tested 2 mg/cm² (face 0.33 mg/cm² before
  education) and ears/temples/neck missed — Azurdia et al. 2000, doi:10.1034/j.1600-0781.2000.d01-3.x.

### 2026-12-20 — Coverage tracker v2: faster, even skin map, product targets, application report

Acting on the analysis above (user chose: lag, head-turn fix, skin map + product targets, report card).
- **Lag:** the hand model (the slow one, ~31 ms) runs every frame; the face model (~15 ms) every 2nd frame —
  faces move less, and the tracker keeps the last face between. Frame rate and GPU/CPU shown in the panel and
  logged per row (`fps`) and per session (`fps_mean`, `delegate`). Replays: 21–27 frames/s on GPU (was ~11 live,
  10–20 in replays).
- **Head turns:** face width is now measured in 3-D (cheek edge to cheek edge with depth), so it stays within 5 %
  for a 40° turn instead of shrinking ~25 %; hand size and touch radius no longer inflate when the head turns.
  Holding gate re-tuned on all three recordings with the new measure: hand > 0.5 face widths and index or middle
  finger bent > 50° (glass frames caught 85 %, all holds 93 %, frames labelled applying rejected 13 % — some of
  those are reaching for bottles).
- **Skin map (`make_regions.py` → `face_map.js`):** a regular 0.5 cm grid laid over the canonical face, each point
  stored as a mesh triangle + barycentric weights, so its position follows the face. 899 points, equal skin area
  each, so coverage % is % of skin: forehead 192, around the eyes 66 (new: brow to cheekbone, incl. the inner
  corner), nose 75, cheeks 180 each, chin and mouth 160; zones to keep off: eye openings 14, lips 32.
- **Products:** serum (face, not round the eyes — eye products are for that skin), moisturiser and sunscreen
  (face + eye area, the area most often missed: Pratt 2017, Lourenco 2019), eye cream (eye area only). The
  chosen product's target points light up, the keep-off points show red; coverage is of the targets only.
- **Contact:** fingertips as before; the palm (knuckles) also counts while the fingertips are on the face (palm
  pressing); keep-off zones count fingertips only (a cupped palm over the eye isn't product on the eyelid).
- **Application report (after Stop; also in the session .json):** coverage of the targets, missed areas
  (< 60 %), evenness (share of covered skin with between half and twice the median contact), left − right cheek
  (once a cheek is ≥ 20 %), spreading time, fingertip speed relative to the face (median and 90th percentile;
  hands matched frame to frame, jumps > 6 face widths/s dropped as glitches), keep-off time, applicator touches
  (a pinched hand reaching the skin, counted per contact). CSV columns now follow the product (the saver takes
  them from the first row; names validated).
- **Checked:** 222 tests (coverage tests rewritten around a realistic face built from the canonical model: map,
  3-frame debounce, 3-D width under a head turn, pinch + applicator count, grip gate, products, keep-off, palm
  rule, speed incl. swapped hands and glitches, report). Replays with recording on: drinking clip **1 %**;
  the user's serum application **63 %** — forehead 0 % and nose missed, cheeks balanced, evenness 80 %, 19 s of
  spreading, 1.3 face widths/s typical, 2.7 s near the eyes/lips, dropper on the skin once or twice (varies
  between runs at the threshold) — matching what the video shows.
- **Limitations:** thresholds from three recordings of one person; speed is not yet linked to a verdict (needs
  labelled "gentle" vs "rough" examples); no ground truth for coverage (a UV check would give one).
- **Report/video:** the skin map and per-product targets make the % meaningful (area of skin, the right skin);
  the report turns the time series into the factors that separate poor from good application.

### 2026-12-20 — Coverage tracker: grams per area, and per-spot history across sessions

The UV check needs a special lotion, so it isn't for a consumer. The dock already weighs what's used: combining
the load cell's grams with where the hands went gives amount per skin area, and saving the per-point contact of
every session lets the same product's sessions be averaged into "which spots are usually missed".
- **Skin area per point:** `make_regions.py` now stores each point's real skin area: the 0.5 cm grid square,
  stretched by how steeply the face slopes there (capped at 3x). The canonical face is life-size (15.3 cm cheek
  to cheek, 8.9 cm between the outer eye corners), so target skin for a serum is 294 cm², the whole map 330 cm².
- **Grams:** at Stop the page asks `serve.py` `/dock-usage`, which reads `usage_events` from `skincare_data.db`
  read-only: lifts returned from 5 min before Record until Stop, ignoring lifts over 10 g (a bottle moved, not a
  face's worth), with the product from the NFC tap as `/api/usage` does. If the dock logged nothing, the typed
  grams are used; they can also be corrected after saving (`/grams`, which recomputes the dose).
- **Dose:** the grams are shared between the covered points in proportion to their contact, over each point's
  area → mg/cm² per point; the report shows grams over covered/target cm², mg/cm² where it went and over all
  the target skin (sunscreen: compared with 2 mg/cm²). Same rule in coverage.js (live report) and serve.py
  (history); a test checks they agree.
- **History:** each session's JSON now keeps the per-point contact counts, target zones and grams. `/history`
  averages all sessions of a product type: per point, the share of sessions it was covered and its mean mg/cm²;
  per zone, coverage, mg/cm² and the share of the zone usually missed (uncovered in over half the sessions). The
  panel draws it on a front view of the face (mirrored like the camera): "Often missed" or "Amount per area".
  Sessions saved before today's change have no per-point data and are skipped.
- **Checked:** 228 tests (dock window and the 10 g rule on a temp database, dose conservation and contact
  weighting, JS = Python dose, grams correction and validation, history of 3 sessions finding the forehead and
  nose as usually missed). Real dock data: the lookup finds the 0.31 g Niacinamide lift at 14:04 and ignores the
  130 g lift. Replay of the serum video with 0.31 g: 0.31 g over 193 of 294 cm² → 1.48 mg/cm² where it went,
  1.05 over all the target skin; chin 2.1, cheeks 1.0–1.3, nose 0.4, forehead 0 mg/cm².
- **Limitations:** grams include product left on the fingers (upper estimate); share by contact assumes each
  touch deposits alike (the first touches carry more); area assumes an average-sized face.
- **Report/video:** this is the load cell and camera combined, as the device intends: the face map of "usually
  missed" spots after a week of routines is the longitudinal result for the analysis section.

### 2026-12-20 — Coverage tracker: step-by-step on-screen instructions with live status

User asked for clear instructions when a process has several steps (e.g. "put the product on the scale"), and
for the screen to say when it's loading or processing, so the system feels responsive.
- **Step card** at the top of the camera view: one instruction at a time ("Step 2 of 4"), a status line saying
  what the system is doing right now (spinner while waiting, ✓ when done, red when something needs fixing), and
  the button for that step. Steps: 1 choose the product → 2 put the bottle on the scale → 3 lift it, take one
  dose, put it back → 4 press Record and spread it; then Recording (live "64% covered. Still to do: Forehead"),
  Processing ("Working out your report…", "Checking the scale…", "Saving the session…", "Updating your
  history…") and Done (next product / same product again). Loading states: starting the camera, loading the
  trackers, starting tracking on the graphics card; clear messages if the camera or trackers are missing.
- **Scale steps follow the dock live:** new `serve.py` `/dock-live` (read-only: latest weight, connected if
  under 6 s old, usage events since the step began). Uses the dock's own thresholds (15 g lift, 1.5 g steady
  band): bottle on → lifted → back on → "Weighing what you used…" → "Used 0.31 g of <product>" from the dock's
  usage event, moving on by itself. If the dock logs nothing within 12 s, the grams come from the readings
  (before − after); over 10 g or no change gives a "try again" message. Scale not sending → says so, with
  "Skip the scale". Record/Space still works from any step.
- The bottom pill now only shows warnings (face not found, applicator on skin, eyelids/lips, holding something).
- **Checked:** 229 tests (`dock_live`: connected/stale/missing database/bad time, new events only). Headless run
  against the live dock: Loading → Step 1 → Step 2 showing the real scale ("Scale reads -3.1 g. Waiting for the
  bottle…") → Skip → Step 4 → Recording with live coverage → Processing → Done/Saved.
- **Report/video:** film the steps: the card changing as the bottle is lifted and returned shows the load cell
  and camera working together in real time.

### 2026-12-20 — Guided coverage session reviewed: stale 2-hour "use", eyelid warning, report placement

The user ran the guided steps end to end (video: FacialTrackingTest/Recording 2026-12-20 160401.mp4). Steps,
live scale and recording all worked: 87.5 % of the serum areas, forehead 53 % (missed), cheeks balanced.
- **Wrong grams (2.81 g, real dose 0.31 g):** the bottle had been off the scale since 14:04; putting it back at
  16:02:25 made the dock log a 2.5 g "use" with a 2-hour lift, and /dock-usage added it to the real 0.31 g lift
  (16:02:33–16:02:50) because its return fell inside the 5-minute look-back. Fixes: the firmware's lift detector
  ignores lifts over 5 min (`max_off_s=300`, a bottle put away, not a dose; needs re-uploading to the dock);
  the coverage server only counts lifts that both start and end in the window and last ≤ 5 min; with the guided
  steps the window starts when step 2 began (no look-back), and step 3 only accepts a lift that began during
  it. The saved session was corrected to 0.31 g (1.06 mg/cm² where it went), with a note in its JSON. The
  bogus event stays in `usage_events` as raw data.
- **Eyelid warning too eager:** in the replay it fired in ~45 of ~400 contact frames while pressing the skin
  just under the eyes. Keep-off zones now need a fingertip within half the touch radius (on the lid, not next
  to it).
- **Report below the fold:** the Done card said "your report is on the right" but it was off-screen; it now
  scrolls into view.
- Checked: hands rubbed together in front of the face were a worry; the replay shows the two palms never closer
  than 0.68 face widths, so no rule needed. Brief false "holding" (~18 frames) remains.
- **Checked:** 230 tests (firmware: a 7-minute lift is no event and the next dose is measured from the
  returned weight; server: a 2-hour and a 6-minute lift are listed but not counted; JS: pressing 0.7 radius
  below the eyelid isn't an eyelid touch). /dock-usage for the session now returns 0.31 g.

### 2026-12-20 — Phone app routine: one clear instruction per moment, and loading/saving states

Same rule as the coverage page (user: say what to do, and say when it's loading or processing).
- **Routine step card:** the heading is now the single thing to do, worked out from the live scale state:
  "Put the <product> on the scale" (Waiting for the bottle…) → "Lift the <product> and dispense about 0.30 g"
  (On the scale: 73.6 g) → "Dispense about 0.30 g, then put the bottle back on the scale" (Bottle lifted…) →
  "Keep the bottle still on the scale" (Weighing what you used…) → wait card "Apply it now, then let it absorb"
  (✓ 0.28 g measured by the scale, timer, "Next: <product>"). No scale / not calibrated: "Dispense…, apply it,
  then tap Applied" with the reason in amber. Readings under 0.1 g aren't shown as a dose until the bottle is
  back (the pad wobbles by a few hundredths).
- **Status lines everywhere:** spinner while waiting, ✓ when done, amber when it needs you; updated in place so
  screen readers announce them. Every tab shows "Loading …" (and an error line if it fails); Start shows
  "Starting your routine…"; Applied/Skip/Skip wait show "Saving and reading the scale…" / "Skipping this
  step…" / "Moving to the next step…".
- **Checked:** headless phone-sized browser against a throwaway copy of the database on another port (own test
  key), feeding fake scale readings: Loading → Start → empty pad → bottle on → lifted → back on → wait card
  with ✓ 0.28 g. The real server and database weren't touched. 230 tests pass (no front-end unit tests).

### 2026-12-20 — Apply camera in the phone routine; coverage stored per routine step with its method

User: link each coverage session to its routine step, store the method version with every derived value, and
put coverage tracking into the phone app with clean, realistic instructions (no data on screen). The coverage
prototype (`coverage/`, port 8600) stays separate and unchanged in purpose.
- **Apply camera (`static/apply.js`):** for every face product (cleanser, toner, serum, moisturiser, sunscreen;
  eye creams get the eye area; spot treatments are left out), once the bottle is back on the scale (or Apply is
  tapped) a full-screen mirror opens: product name and step on top, one instruction in a bottom sheet
  ("Spread it over your face, starting with your cheeks" → "Now your left cheek" → "Now your forehead" → "That
  looks even"), a soft blurred gold sheen where product has gone, and a Done button. Warnings replace the
  instruction for at least 1.6 s ("Keep it out of your eyes", "Keep it off your lips", "Keep the dropper off your
  skin", and "Put the bottle down so both hands are free" only after 1.5 s of holding). Status lines say "Starting
  the front camera…", "Loading face tracking…", "Saving how you applied it…". No numbers, dots or percentages.
  Camera refused or tracking unavailable → amber reason, apply as usual, Done still works (stored as untracked).
  The models load once and are preloaded while the user is dispensing.
- **Linked record (1):** new table `step_coverage` (schema v8; automatic backup of the v7 file) with
  session_id, step_id, bottle_id, product type, start/end/duration, per-point contact counts, the phone's
  report, the step's grams from the scale, and the server's dose (mg/cm² over the target, over covered skin and
  per area). Endpoint `POST /api/sessions/{id}/steps/{step}/coverage` (idempotent by event id; 409 if the step
  has moved on; 422 if the touch list doesn't match the face map). A camera step's absorb timer now starts at
  Done rather than at apply. Grams, coverage, mg/cm² and the routine's skin feel now join through one session.
- **Method versions (2):** every derived value records what produced it: coverage `method` (version
  `coverage-2026-12-20.4`, radius, min frames, pinch/grip/avoid thresholds, max speed, face-map size and
  spacing, face-model rate, GPU/CPU), dose `dose-2026-12-20`, adherence `adherence-v1` plus the weigh-station
  thresholds (`station.METHOD`). The prototype's saved sessions carry the same `method` and dose version.
- **Serving the tracker:** `/coverage-lib/` serves only `coverage.js`, `face_map.js`, and the MediaPipe bundle,
  wasm and models; nothing else in `coverage/` (tested, including `../` paths).
- **Checked:** 236 tests (new `tests/test_step_coverage.py`: product types; bottle returned → waits for the
  camera → record linked to session/step with 1.1 g and per-area mg/cm²; absorb wait starts after Done;
  untracked fallback; replay; 409 before apply; method on adherence; file whitelist) and the JS tracker test
  (method). Headless phone-size Chrome on a throwaway database copy (port 8701, test key) with the recorded
  serum clip as the camera and fake scale readings: dispense → camera opens → instructions moved from cheeks to
  forehead → Done → "Let it absorb", and the stored row had serum, 0.28 g, 0.95 mg/cm² over the target,
  forehead 0, method and dose versions. Two fixes from the screenshots: Done button styling and a 1.5 s delay on
  the "put the bottle down" warning. The real database isn't changed until the server restarts (then migrates
  to v8 with a backup).
- **Report/video:** shows the step from the user's side (a mirror and one sentence) while the data side is
  complete; good clip: dispense on the dock, phone propped up, sheen filling in, timer.

### 2026-12-20 (evening) — Dock firmware updated; server restarted on the new code

- `firmware/scale.py` (lifts over 5 minutes are not a use) copied to the dock over USB (now COM8, was COM7)
  and the board reset. Calibration on the board kept (`scale_cal.json`); weights resumed within seconds.
  The empty pad read about −5.3 g afterwards, outside the automatic zero's ±3 g capture, so it needs one
  Zero from the app.
- Phone and dock servers restarted by the supervisor; the database migrated to v8 (backup
  `skincare_data.db.backup-v7`). The dock is about to move to a battery pack, so the indoor temperature and
  humidity series may change place from here on.

### 2026-12-20 (night) — Routine rebuilt as one guided mirror view (from the user's phone recording)

The user's screen recording (`FacialTrackingTest/WhatsApp Video 2026-12-20 at 22.43.04.mp4`, iPhone, dock on
battery and offline) showed the routine was hard to use:
- the camera screen stayed on "Getting the camera ready / Starting the front camera…" although the video was
  showing, so tracking never started (on iPhone the `video.play()` promise can stay pending; the code waited on it);
- the camera view didn't cover the screen; the routine page and "End routine early" showed underneath;
- Today and Routine showed long product lists with reasons; the step page, the camera and the timer were three
  separate screens, with Apply → Done → timer taps for every product.

Changes (user: always the apply view, an instructional guided routine from the start, no big product list,
minimal tapping after Start):
- **One full-screen guided view (`static/guide.js`, replaces `apply.js`)** from Start to the last product: the
  front-camera mirror throughout; top: progress bars, product photo and name, End; bottom sheet: one instruction,
  one status line, and a button only when needed. Each product: "Put the <product> on the scale" → "Dispense
  about 0.30 g" → "…then put the bottle back" → spreading with the gold sheen and live instructions ("Now your
  right cheek") → "Let it absorb" with a big countdown and "Next: <product>" → next product, all automatic.
  Spreading finishes by itself once every area looks even and the hands come down for 2.5 s (Done is there to
  finish early). After a rinse-off cleanser: "Rinse with water and pat dry, then put the <next> on the scale".
- **Taps:** Start (which also grants the camera). With the scale working, nothing else; with the scale offline
  or uncalibrated, one "Ready" per product. Skip / Skip wait are small text links.
- **Camera start no longer waits on `play()`** (waits for the first frame, at most 4 s); the camera and model
  loading show as a small pill ("Starting the camera…", "Loading face tracking…") without blocking the steps;
  the screen is kept awake (Wake Lock) during the routine.
- **Today:** each routine is a card with product photos, "6 products, about 9 min" and Start; names behind "See
  products". No reasons or wait tags in the list. No scale weights on the routine screens.
- **Phone errors are logged:** `POST /api/client-log` appends camera/tracking errors to `client.log` (git-ignored),
  since the phone has no console. Steps now say whether they are rinse-off (`rinse_off`).
- **Checked:** 238 tests. Headless phone-size Chrome on a throwaway database copy (port 8701, test key), the
  recorded serum clip as the camera and fake scale readings: Today card → Start → "Put … on the scale" → "Dispense
  about 0.30 g" → lifted → back → spreading ("Now your left cheek", "Now your right cheek", "Now your forehead",
  warnings) → Done → "Let it absorb 0:58, Next: …" → Skip wait → next product → scale readings stopped →
  "Dispense about 0.30 g into your hand / Ready" → Ready → spreading → End → summary. Found and fixed one bug
  (summary used a removed helper). Real servers restarted on the new code.
- **Report/video:** before/after of the same routine (recording vs new guided view); a good example of a
  usability test changing the design.

### 2026-12-21 — Routine: where-to-apply mask, hand washing and skin prep, shorter routines, done state

From the user's second phone recording (WhatsApp video 2026-12-21 10:39): the dock was offline, so every
product needed a Ready tap; Done was tapped on every product; the lips/eyes warning only appeared after touching
them; two eye creams were in one morning routine (6 products); after finishing, Today still offered "Start
morning routine".

- **Research (for the report):** the AAD's order is cleanse, treat, moisturise, protect, and it warns that too
  many products irritate. Its basic advice is cleanser and sunscreen, plus one product for your main concern.
  Cleveland Clinic says to use as few products as possible, one serum at a time, AM about 3 steps and PM 3–4,
  and a moisturiser usually instead of a separate eye cream. The AAD also says: wash your hands first; cleanse
  with lukewarm water then pat dry; moisturiser on still-damp skin; retinoid 20–30 min after washing on dry
  skin; sunscreen last. Sources:
  - aad.org/public/everyday-care/skin-care-basics/care/apply-skin-care-certain-order
  - …/skin-care-in-your-20s
  - …/face-washing-101
  - …/dry/dermatologists-tips-relieve-dry-skin
  - …/care/how-to-remove-makeup
  - health.clevelandclinic.org/proper-skin-care-product-order
  - my.clevelandclinic.org/health/treatments/23293-retinol

  No authoritative source was found for "toner or hyaluronic acid on damp skin", so that rule was left out.
- **Product selection (`app/recommend.py`):**
  - One product per step (serum, eye and other were 2).
  - At most `MAX_PRODUCTS` = 5 per routine; over the cap, Other goes first, then toner, then eye.
  - The serum whose active suits the time of day wins (vitamin C AM; retinoid/acid PM); otherwise
    least-recently-used, so serums and eye creams take turns day to day.
  - Clashing actives are checked before the one-per-step rule, so the reason shown is the useful one.
  - The user's morning went from 6 to 4 products (serum, eye, moisturiser, SPF), evening from 5 to 4. The
    serum alternated between two runs (Génifique, then Niacinamide).
- **Skin state per product** (`recommend.skin_state`, in each step as `skin`): rinse-off = wet, retinoid = dry,
  moisturiser = damp, otherwise no rule. The guide turns it into one line before the bottle, e.g.:
  - "Rinse with lukewarm water / Then pat your face completely dry"
  - "Splash a little water on your face first; it goes on slightly damp skin"
- **Hand washing:** the routine opens with "Wash your hands with soap and water", a 20 s countdown that moves on
  by itself (or as soon as the bottle is lifted).
- **Where-to-apply mask:** from the start of each product, the tracker runs without counting and draws a mask
  (a second canvas): the product's target skin as a soft light wash, keep-off skin (eyes, lips) in red, the
  applied sheen on top. The user sees where it goes before touching the face; the warning text is still there.
- **Fewer taps:**
  - Scale offline: fingertips on the face for 0.7 s after "Dispense … into your hand" = dispensed, and
    spreading starts. Ready appears only without face tracking, or after 10 s with nothing happening.
  - Spreading finishes by itself when the hands come down and it's even (2 s), or ≥ 45 % covered (3.5 s), or
    after ≥ 3 s of spreading and 8 s with the hands down. Done became a small "I'm done" link.
- **Done state and history:**
  - `GET /api/today` now includes `history` (`plans.history`): today's finished routines, an 84-day grid (0/1/2
    routines per day), this week's count and the streak. Complete and partial count; abandoned doesn't.
  - Today shows "Morning routine complete" (tick, finish time, products done, "Do it again") and a
    contribution-style grid ("Your routines, 1 of 14 this week").
  - The summary title is "Morning/Evening routine complete".
- **Checked:**
  - 242 Python tests. New ones: one serum suited to the time of day; the cap drops toner first; skin-state
    rules; history grid/today/streak. Two tests rewritten for one product per step. JS tests pass.
  - Headless phone-size Chrome on a database copy (port 8701, test key) with the serum clip as camera:
    - Today shows the real "Morning routine complete" card.
    - Do it again → wash countdown → moved on by itself after 20 s → "Put … on the scale" → lifted/returned
      → spreading with the mask → **finished by itself** → absorb → next.
    - Scale readings stopped → "Dispense about 0.10 g into your hand" → the face touch in the clip **started
      spreading with no tap** (Ready showed only after 10 s).
    - Summary "Morning routine complete" → Today card and grid.
  - The mask was too faint at first (light 0.16, red 0.42 alpha) and was strengthened (0.30 / 0.62, less blur).
- **Report/video:**
  - Before/after of the morning routine (6 → 4 products) with the research as justification.
  - The red/light mask before touching is a good video shot.
  - The grid is a simple adherence-over-time figure.

### 2026-12-21 — Today: the routine for this time of day is the big one

User request: before starting, the morning routine's button should be big in the morning, and the evening
routine's in the evening.

- **Change (`static/app.js` renderToday, `app.css`):**
  - The routine for this time of day comes first as a large card: bigger title and product photos, and a
    full-width 64 px Start button. Morning is 04:00–14:59 on the phone's clock, evening otherwise; a routine
    in progress always takes the top.
  - The other routine is one compact row (name, "N products, about M min", a small Start). Once finished, it
    becomes a one-line "… complete, finished at …" row.
  - Empty days in the routines grid are now visible in light mode too.
- **Checked:** headless phone-size Chrome on a database copy, screenshots at the real time (morning: "Morning
  routine complete" card on top, evening as a row) and with the clock set to Tokyo (evening: big "Start evening
  routine", morning as a done row). Static change only; the live app serves v=23 without a restart.
- **Report/video:** the home screen adapts to the time of day.

### 2026-12-21 — Dock power: automatic on / standby

**Why:** the dock now runs from a battery pack. The user asked for off / on / standby (only the temperature
sensor drawing power), controlled automatically.

**Earlier the same day:** "Dock offline" turned out to be the HX711. Since the dock was re-powered at 10:00 it
had almost never signalled "ready", and the few readings were near-all-ones (−16385, −262145…: no power or DT
loose). Only 12 weights arrived in 1.5 h, so the 15 s online check failed between the 30 s temperature uploads.
The user reseated the wires and readings came back (−0.6 g empty).

- **Modes:** `on` (scale, NFC, Wi-Fi awake, as before) and `standby`. True "off" isn't offered: an ESP32 can't
  power itself back on, and that needs hardware (a latching power switch).
- **Standby on the dock:**
  - HX711 powered down (SCK held high, ~1 µA).
  - PN532 PowerDown (woken by the next I2C command, then re-initialised).
  - CPU 240 → 80 MHz.
  - Wi-Fi modem sleep (`PM_POWERSAVE`; `PM_NONE` again when on, since modem sleep made it miss packets).
  - Temperature every 30 s as always, so the indoor series stays continuous.
  - Firmware: `set_power()` in `main.py`; `hx711.power_down/up`, `pn532.power_down`, `net.set_power_save`.
    Coming back on resets the lift detector and leaves a gap in `seq` for the seconds asleep.
- **Who decides (`app/power.py`, `power-v1`):** the laptop; the dock just follows. Every upload reply carries
  `power` (readings every 30 s, so it wakes within ~30 s), and every upload reports the dock's mode
  (`devices.power`). The automatic rule, first match wins:
  1. The user's setting (Automatic / Always on / Standby).
  2. A routine running or a scale request waiting.
  3. The app opened in the last 10 min (`/api/today` or `/api/sessions/current`, noted at most every 30 s).
  4. Routine times 06:00–11:00 and 19:00–24:00.
  5. Otherwise standby.
- **Online check:** a dock in standby counts as online if seen within 75 s (it uploads every 30 s), so the badge
  doesn't flicker.
- **App:**
  - The badge says "Waking the dock…" while it comes out of standby, and "Dock offline" only when nothing arrives.
  - The routine's "Put … on the scale" says "Waking the scale…" instead of falling back to manual.
  - Scale → "Zero, recalibrate or power" has a Dock power setting and a line saying what the dock is doing now.
  - `GET/PUT /api/dock/power`.
- **Schema v9:** a `kv` table (power setting, app last seen) and `devices.power`. The real DB was backed up as
  `skincare_data.db.backup-v8` by the migration.
- **Battery-pack caveat:** many power banks switch off below ~50–100 mA. Standby may fall below that; check by
  leaving the dock in standby for a few minutes.
- **Checked:** 246 tests. New `tests/test_power.py`: reply carries the mode and the dock's report is stored;
  setting overrides; opening the app wakes the dock and reports "waking"; 03:00 is standby and 07:30 is on; a
  standby dock is online at 40 s and offline at 90 s. Reply-shape tests ignore `power`; migration tests expect
  v9. Servers restarted (schema 9, app v=24).
- **On the dock (USB, COM8):** firmware uploaded and watched over serial.
  - Boot outside routine hours and with the app closed → `[power] standby`, HX711 and PN532 powered down.
  - Setting "Always on" → woke ~20 s later at the next temperature upload; scale and NFC back.
  - Automatic → standby again.
  - Temperature kept arriving every 30 s throughout.
- **Problem found and fixed:** the HX711's zero jumped over a power-down cycle (+11.4 g once, about −6 g
  another time), enough to cross the routine's 3 g "bottle on the pad" threshold.
  - Fix: before sleeping the dock keeps the last reading. After waking, once 3 s of readings are within 0.5 g,
    a change under 20 g counts as power-up drift: the offset is moved back and reported as an `auto_zero`
    ("Zero restored after standby").
  - A bigger change is treated as a real bottle put on or taken off while asleep.
  - Re-test: 3.06 g before standby → 2.85 g after waking ("Zero restored after standby (−2.9 g)").
- **Report/video:**
  - Power budget: on vs standby current (measure with a USB power meter if available).
  - The 10:00–11:30 weight gap is a good example of a sensor fault detected from the data.

### 2026-12-21 — Before and after face photos, taken by the routine

**Why:** the user asked whether the app takes daily before/after pictures (it didn't) and asked for it. The
aim is skin change over days.

- **Taken without a tap (`static/guide.js` `tryPhoto`/`cropFace`):** the front camera is already on for the
  routine.
  - The guide takes a photo when a stage asks for one and the face has been in view for 0.7 s: facing the
    camera (nose within 9 % of the face width from the centre), at least 20 % of the frame wide, moving less
    than 1.2 % per frame, and no hands in the picture.
  - **Before:** during hand washing or before the first product is applied (bare skin).
  - **After:** a new last moment for a finished routine, "Morning routine complete / Look at the camera for
    your after photo". It closes by itself after the photo, or after 12 s, or with "Skip photo". A routine
    ended early goes straight to the summary.
  - The photo is cropped to the face from the landmarks (4:5, 480 × 600 JPEG), mirrored as the user sees
    it, so days line up. A soft flash and "Before photo saved" confirm it.
- **Stored privately:**
  - `face_photos/` next to the database (git-ignored); table `face_photos` (schema v10, one before and one
    after per routine, a retake replaces).
  - Each photo stores its capture quality (yaw, face width). Never in the exported dataset.
  - Served only with the API key (the app fetches them and shows blob URLs).
  - Routes: `POST /api/sessions/{id}/photos/{before|after}` (raw JPEG; 422 if not a JPEG, 409 if photos are
    off), `GET /api/photos`, `GET /api/sessions/{id}/photos`, `GET /api/photos/{id}.jpg`, `DELETE`,
    `PUT /api/photos/settings`.
  - `GET /api/sessions/{id}` returns a routine's state after it ended, so the summary is correct when the
    last step completes by itself.
- **In the app:**
  - The summary has a "Before and after" pair.
  - Today has a Skin diary: one photo a day (the morning "before" first). Tap a day for its pair and "Delete
    these photos". A switch turns photos off.
- **Checked:**
  - 249 tests. New `tests/test_photos.py`: save, list, serve, retake replaces; key required; non-JPEG and
    wrong kind are 422, unknown routine 404; turned off is 409; delete removes the file.
  - Headless run with the serum video: the routine ended in "Morning routine complete / Look at the camera…";
    the after photo was taken by itself and saved (45 KB face crop); the summary and Skin diary show it.
  - The before photo wasn't taken in the test, because the clip has a hand near the face throughout. That is
    the no-hands rule working; on the phone it's taken while you stand back after washing.
  - Crop widened (1.55 → 1.85 × face height) after seeing the first photo; switch layout fixed.
  - Servers restarted: schema 10, backup `skincare_data.db.backup-v9`, app v=26.
- **Report/video:**
  - The Skin diary is the visual for "does the routine help over weeks".
  - Privacy design (local only, key-protected, excluded from the dataset, off switch) is worth a paragraph.

### 2026-12-21 — Dock silent in standby: sensors unplugged, and two standby flaws fixed

- **Seen:** nothing from the dock from 11:52 to 12:59, with the battery pack on.
- **Diagnosis:** the dock was plugged in by USB with the battery attached and read over serial. The program
  was running, Wi-Fi up, uploads returning 200, but `i2c.scan()` returned `[]` at 80 and 240 MHz. Neither the
  SHT31 (0x44) nor the PN532 (0x24) answered, and SDA/SCL read high. So the I2C sensors had lost power or
  ground (loose wire, like the HX711 earlier).
- **Flaw 1:** in standby the dock only sends temperature, so with that sensor gone it sent nothing. It looked
  dead and, since the mode only arrives in upload replies, could never be woken.
- **Flaw 2 (latent):** Wi-Fi modem sleep in standby; the firmware's own earlier note said it made uploads time
  out.
- **Fixes (firmware):**
  - Wi-Fi modem sleep is never used.
  - Fail-safe: a standby dock with no successful upload for 120 s (`STANDBY_FAILSAFE_S`) wakes itself.
  - The dock refuses standby while the temperature sensor is failing (`state['sht_ok']`), and wakes if it
    fails during standby.
- **Checked on the dock:**
  - The fail-safe fired after 120 s ("no upload for 120 s: waking up").
  - With the sensor-health rule it stays on with the sensors missing; the server sees it (`power = on`, seen
    within seconds).
  - Standby now saves less power: the HX711, PN532 and CPU go down, but not the radio.
- **Hardware fixed (13:28):** the user reseated the I2C wires. The scan then found 0x24 (PN532) and 0x44 (SHT31).
  After a restart, temperature readings resumed (25.2 °C, 43 %RH), and the dock went back to standby by itself
  (quiet hours, sensor healthy).
- **Report:** an example of a fault found from the data and the serial log, and of a design flaw (one-way
  control channel) found in testing. Good material for the reliability/limitations section.

### 2026-12-21 — Test video 3: rinse, timers, which bottle is on the pad, thumbs-up

**Why:** the user's third phone recording (evening routine, 13:53) and the server/dock logs for the same minutes
showed these faults:

1. **No rinse.** After the cleanser's camera stage the app went straight to "Dispense 0.30 g" of Niacinamide
   with cleanser still on the face.
2. **No massage time.** The cleanser stage ended when the hands came down (~50 s), with no countdown.
3. **Previous bottle taken for the next.** The cleanser (61.9 g) was still on the pad when the serum step
   started. The 30 s look-back took lifting it off as "Niacinamide lifted", so the app sat on "Bottle lifted…"
   for 1½ min.
4. **No NFC check.** No tag was read during the routine (the last read was 13:48), and nothing needed one:
   any weight change counted as the right bottle.
5. **Phantom doses at Start** (13:49–13:50, logs only). The empty pad read ~10 g after restarts. Its drift
   looked like a lift-and-return, so two products were "applied" within a second of Start, three times.
6. **Wording.**
   - "Keep the dropper off your skin" appeared for a pump cleanser.
   - "Wet your face" was a subtitle that was missed.
   - Bright Reveal "Spot Fading" Serum-In-Cleanser was classed as a spot treatment, so it had no camera stage.

**User errors noted:**
- Not zeroing after the restarts (the cause of fault 5).
- Dispensing the cleanser onto a dry face.
- Leaving the used bottle on the pad.
- Phone at 4 % with notifications covering the panel.

**Changes:**
- **Scale (`app/station.py`):**
  - `clear_first`: a step's readings only count after the pad has been seen empty, unless this step's own tag
    has been read. Until then the state is `occupied`.
  - Steps after the first no longer look back 30 s.
  - Stable readings under `MIN_BOTTLE_G` (15 g) are not a bottle.
- **NFC (`app/routine.py`):**
  - `step_tag()`: whether the step's bottle has a tag and what the reader saw during the step.
  - `auto_apply` needs the step's own tag for a tagged bottle.
  - `current.tag` is sent to the phone.
- **Phone, scale and tag messages:**
  - "Take the ‹last bottle› off the scale", or "Take everything off the scale / Zero the scale" (`occupied`).
  - "That's the ‹other bottle›; put ‹X› on instead" (no thumbs-up while it's there).
  - "Can't read its tag / Use it anyway" after 8 s on the pad, or "Was that ‹X›?" when a dose was measured
    without the tag. "Use it anyway" waives the tag, and the dose still counts when the bottle is put back.
  - "✓ Recognised" when the tag matches.
- **New stages, each with a countdown, a link and a thumbs-up:**
  - Wet your face (10 s) before a wash-off product.
  - Massage countdown (60 s) during a wash-off product's camera stage; spreading can't finish by itself
    before it ends, and there's a buzz when it does.
  - "Rinse it off with lukewarm water" (30 s), then "Pat dry" or "Pat lightly, leave it damp" (10 s),
    according to the next product's skin state. Pat dry is skipped if the next product goes on wet skin.
  - The absorb wait is renamed "Leave it to absorb".
- **Thumbs-up:**
  - `isThumbsUp` in `coverage/coverage.js`: a fist with the thumb straight up, its tip the highest point of
    the hand, at least 3 fingers curled. It uses the hand points the guide already tracks.
  - Held for 1 s, with a filling ring; it does the stage's `desc.thumbsUp`, once per stage.
  - A hint line shows what it will do. It's off while the bottle is lifted, since a grip can look like one.
- **Wording:**
  - "Keep the bottle off your skin" (the dropper wording is kept for serums).
  - `care.application`: "dark spot" / "spot fading" and every wash-off product count as whole-face.

**Checked:**
- 257 tests (new `tests/test_identity.py`: drift, previous bottle, tag wait, wrong tag, use-anyway dose,
  plus a spot-fading test) and the JS thumbs-up shape tests (thumbs-up, down, open hand, tucked thumb).
- A headless evening routine on a DB copy with fake weights and NFC scans showed, in order: wash, wet face,
  take everything off, can't read its tag, recognised, 60 s massage, rinse, take the cleanser off the scale,
  and wrong bottle.
- The thumbs-up itself is only tested on synthetic hand points; it needs trying on the phone.

**Open:** why no tag was read in the video's routine is not known (tag position over the reader, or the reader
not polling). The app now says so instead of carrying on silently.

**Report/video:** a good "test → diagnose from logs → fix" example. The identity check (weight + NFC) and the
touch-free thumbs-up are worth a paragraph each.

### 2026-12-21 — Actions aren't timed; thumbs-up only away from the face; easier before photo

**Why:** the user said an action such as "wet your face" can take longer and shouldn't be time-limited: only
skincare times should be counted down, and actions should end with a thumbs-up. The user also asked to confirm
the before/after photos are in the routine. None were saved from the 13:53 run, and there were no client errors.

**Changes:**
- **No countdown on actions:** wash hands, wet the face, rinse and pat dry each wait until a thumbs-up (or the
  link). Only the 60 s massage of a wash-off product and the absorb wait still count down.
- **Before photo (`tryPhoto`):** it now needs no hand over or beside the face (face box + 25 % / 15 %), instead
  of no hand anywhere in the picture. At a sink the hands are rarely out of view, which is probably why the
  13:53 run took none. It is also asked for during "Wet your face", while the skin is still bare.
- **Thumbs-up:** it only counts for a hand away from the face. In a headless run a hand spreading product
  registered as a thumbs-up and moved a step on. Each thumbs-up is now logged to `client.log`.

**Checked:**
- 257 tests and the JS tests pass.
- Headless: the wash step stayed put for 25 s with no countdown; rinse and pat had no countdown; the massage
  and absorb timers remain.
- The before photo was saved by itself, twice, from the test video (hands near the face at times).
- 2-minute soak on a "Move on" step with the hands-on-face video: no thumbs-up fired, nothing applied.
- After photo: unchanged; it was checked earlier ("Morning routine complete / Look at the camera").

**Report:** a distinction worth stating: user-paced actions vs product-timed steps.

### 2026-12-21 — Before/after photos as their own oval steps; the camera zooms to the face

**Why:** the user asked for the before and after photos to be intentional steps with a clear instruction and an
oval to line the face up with. During product steps, the selfie camera should zoom into parts of the face, or at
least centre it, so it does better than a mirror.

**Photo steps (`static/app.js`, `static/guide.js` `photoGuide`):**
- **Before photo:** the first step of every routine (before hand washing). Its title reads "Before photo:
  line your face up with the oval", with "Skip photo" as the link.
- **After photo:** the last step of a finished routine, titled "‹Evening› routine complete". It is no longer
  time-limited (the earlier 12 s timeout is gone).
- **The oval:** a dashed oval (3:4, 64 vw) with the rest of the picture dimmed. The face's hairline-to-chin
  must fill 60–95 % of it, centred within 12 % sideways and 10 % vertically.
- **One instruction at a time:** "Lower your hands", "Move a little closer / back", "Move a little to your
  right / left" (mirror sense), "Bring your face up / down a little", "Look straight at the camera" (yaw
  ≤ 0.12, loosened from 0.09 after a natural pose failed it), "Hold still". A new instruction shows only after
  holding for 0.5 s, so it doesn't flicker.
- **Capture:** when the face is lined up, the oval turns solid gold with "Hold still…". After 0.7 s the photo
  is taken (face crop, mirrored), there is a flash and "Before photo saved", and the step ends by itself.
- The photos are no longer taken in passing during other steps.

**Framing (`frameView`):**
- During product steps, the camera picture, the mask and the sheen zoom and move together (CSS transform on a
  `.guide-stage` wrapper) so the face fills about 42 % of the screen height, centred at 36 %.
- While spreading, it leans 60 % towards the area being instructed ("Now your left cheek") at about 62 %
  fill, with a maximum zoom of 2.2×.
- It eases each frame, never shows past the edge of the picture, holds for 1.5 s when the face is briefly
  lost, and resets for photo and action steps.
- Tracking always uses the full camera frame, so accuracy is unchanged.

**Checked:**
- 257 tests and the JS tests pass.
- Headless, using frames from the user's video as the camera:
  - the oval step gave directions ("Move a little to your right": the face was left of the oval on screen,
    and mirror-correct);
  - with the face placed in the oval, the before photo was taken by itself, saved as a face crop, and the
    routine moved on to hand washing;
  - zoom: 1.1× at dispensing and 1.6–1.7× while spreading on the cheek, with the red eye mask staying on the
    eyes.

**Report/video:** the oval makes photos comparable day to day (same distance and angle), which matters for
judging skin change. Digital framing is a selfie-camera advantage over a mirror.

### 2026-12-21 — Thumbs-up: quicker, one gesture moves one step, white icon

**Why:** the user's real test showed three problems:
- a thumbs-up took a while to register;
- the thumb takes 1–2 s to lower, and in that time it also completed the next few steps;
- they don't like the emoji.

**What (`static/guide.js`, `static/app.css`):**
- **Hold time:** 1.0 s → 0.6 s. Missed detections shorter than 0.25 s while the thumb is held no longer
  restart the ring, which was the main cause of slow registering: the hand model drops the odd frame.
- **Release before re-arming:** after a thumbs-up fires, no further thumbs-up counts until none has been seen
  for 0.5 s. A thumb still up as the next step appears does nothing; the user lowers it and raises it again.
  Re-arming is also kept if the action fails.
- **Icon:** the 👍 emoji is replaced by a white thumbs-up icon (inline SVG, Material "thumb_up") in the ring
  and in the hint line. The "Got it" pill is now plain text.

**Checked:**
- 257 tests and the JS tests pass.
- A headless run with frames from the user's video worked through to spreading, and the hint shows the white
  icon.
- The release rule can't be exercised headless (no fake-camera thumbs-up). It needs the user's next real run.

**Report/video:** gesture input needs debouncing like a physical button: fire on press, re-arm on release.

### 2026-12-21 — Test videos 4 and 5: thumbs-up missed on portrait cameras (aspect bug), fixed

**Videos:**
- **16:46 (old version, before v31, still showing the emoji):** the client log shows the chain-skip the user
  reported. One thumbs-up gave "Done washing" at 16:42:05.6, then "Wet your face: Done" 1.1 s later. At
  16:42:49 it gave "Done" and then "Move on" 1.2 s later. The v31 release rule already fixes this.
- **16:51 (v31):**
  - **Before photo stage:** worked. It said "Move a little closer", then "Hold still", then "Bring your face up
    a little", and the photo was saved in about 4 s.
  - **Washing stage:** the user held thumbs-ups for about 15 s and none registered.
  - No user error: the thumbs were clear. Some were held in front of the chin, which was the second cause.

**Diagnosis:** both videos were replayed headless through the same MediaPipe hand model, logging every
frame's checks.
- **The shape test failed on almost every frame:** "thumb is up" failed in 149 of 151 hand frames in the
  16:51 video.
- **Cause:**
  - MediaPipe's normalised x is a share of the frame width and y a share of the height. On a portrait camera
    (576×1280, aspect 0.45) one unit of x is about 2.2× longer than one unit of y.
  - The rule compared the thumb's vertical length with the wrist-to-middle-knuckle length, which in a
    sideways fist is mostly horizontal. So the thumb measured less than half its real length.
  - The unit tests used square coordinates, which hid it.
- **With the aspect corrected,** shape hits went from 0 to 87 frames (16:51 video) and from 13 to 107
  (16:46 video).
- **The away-from-face rule** (face box widened by 25 %) then rejected 83 of the 87, because the thumb was in
  front of or beside the chin.

**Fix:**
- **`coverage.js`:** `isThumbsUp(hand, aspect)` scales x by width/height before measuring.
- **`guide.js`:** passes `videoWidth / videoHeight`.
- **Away-from-face rule:**
  - It now applies only on product steps (dispensing, spreading, waiting), with a 10 % margin.
  - On washing, wetting and rinsing steps a thumbs-up counts anywhere.
  - On product steps the hint reads "Thumbs-up (away from your face): …".
- **Tests (`tests/js/coverage.test.js`):** a real thumbs-up hand captured from the 16:51 video, which failed
  before the fix and passes after, plus a portrait-scaled synthetic hand and a portrait thumbs-down.

**False-trigger check:**
- The corrected rule ran over the 14:04 video (3 min of hand spreading of cleanser and serum; about 4,000
  frames as the feed looped). It found 7 isolated single-frame shape hits, 5 of them away from the face.
- There was no run anywhere near the 0.6 s hold, so a false trigger can't fire.

**Checked:** 257 tests and the JS tests pass. Live at v=32.

**Report/video:** a good example of a sensor-geometry bug: the landmark coordinates are not isotropic.
It was found by replaying real footage through the model rather than trusting synthetic tests. Worth a line
in the testing section.

### 2026-12-21 — Icons for each kind of step: Scan (NFC), Weigh (scale), Apply, Wait, Prep, Photo

**Why:** the user asked for clear icons that tell NFC reading, using the scale, and applying apart, or a better
grouping if there is one.

**Grouping:**
- **Photo:** the before and after photos (camera icon).
- **Prep:** wash, wet, rinse, pat dry (water-drop icon, with the action as its label).
- **Scan:** the NFC tag (contactless waves).
- **Weigh:** the scale (scale icon).
- **Apply:** spreading (hand).
- **Wait:** absorbing (timer).

**What (`static/app.js` `phaseStrip`/`guideDesc`, `static/guide.js` `drawPhases`, `static/app.css`):**
- **Product steps:** the top of the instruction card shows that product's own sequence: Scan (only if the
  bottle has an NFC tag) → Weigh → Apply → Wait (only if it has an absorb time and isn't rinse-off).
  The current kind is a gold chip, finished ones are ticked, later ones are dimmed.
- **When Scan ends:** Scan lasts until the tag is recognised, or "Use it anyway" is chosen, or the bottle is
  lifted. A wrong, unknown or unread tag stays in Scan.
- **Steps without a product:** a single chip ("Photo", "Wash", "Wet", "Rinse", "Pat dry").
- **Icons:** white line icons (inline SVG, `currentColor`).
- **Screen readers:** the strip announces the current kind.

**Checked:**
- Headless routine run (scratchpad DB):
  - Wash: `now:Wash`.
  - Bottle not yet down: `now:Scan todo:Weigh todo:Apply`.
  - After the tag was read: `done:Scan now:Weigh todo:Apply`.
  - Spreading: `done:Scan done:Weigh now:Apply`.
- Screenshots looked over at 4× zoom.
- 257 tests and the JS tests pass. Live at v=33.

**Report/video:** the strip makes the IoT split visible to the user. Scan is the NFC reader, Weigh is the
load cell, Apply is the camera. It is also a good figure for the report.

### 2026-12-21 (evening) — Report figures for the analysis section (`scripts/make_figures.py`)

**What:** a script that reads `skincare_data.db` read-only and writes four one-column (3.5 in) figures as PNG
(300 dpi) and PDF, plus `figure_stats.json`, to `docs/figures/`. Captions and key numbers are in
`docs/figures/README.md`. Added `matplotlib` to `requirements-dev.txt`.
- E1: dock vs outdoor humidity and temperature, 13–21 Dec, with routine starts and detected humidity spikes.
- E2: the routine in the video (21 Dec 17:19): dock humidity and load-cell trace on one time axis, step bands.
- E3: load-cell dose against the target dose per product type.
- E4: fingertip coverage per face area across all tracked applications.

**Why:** section E of the video and the analysis section of the report need real figures from the collected
data; a script makes them reproducible.

**Findings:**
- Dock RH vs outdoor RH: r = 0.18 (temperature r = −0.03), over 424 matched 15-min means.
- 12 humidity spikes (> 4 %RH over a 2-h rolling median). The two largest (+11.7, +15.7 %RH) were during routines.
- The recorded routine took the dock from a 49.4 % baseline to 65.8 %.
- Doses: median 0.40 × target, n = 11.
- Coverage: forehead median 5 %, right cheek 81 %, n = 18 applications.

**How checked:** ran the script and viewed every PNG; fixed label collisions, a clipped axis label and a baseline
outside the plotted range. Series colours checked with the dataviz palette validator: all checks pass, but
orange is below 3:1 contrast, so the lines are directly labelled and outdoor is dashed. Gaps longer than
10 min (dock) or 40 min (weather) break the lines instead of being bridged. "Uncertain" (pre-NTP) dock samples
are excluded.

**Report/video:** these are the section E figures. The dose and coverage numbers come from only 1–2 days of
guided routines (from 20 Dec), so present them as early results.

**Tests:** 257 passing (`.venv\Scripts\python -m pytest -q`).

**Data in the database at end of day:** 501 indoor readings, 185 weather readings, 4,114 weight samples,
29 scans, 8 products / 8 bottles, 0 usage events (load cell not yet calibrated).

**Still to do:** calibrate the load cell (tare, then a known mass); test an NFC tap and a full routine on the
hardware; permanent ARP fix on the laptop; mark duplicate old products as finished.

---

### 2026-12-21 (late) — Report: annotated photo figures and a load-cell signal figure

1. **What:** `report/make_report_figures.py` builds three figures for `report/main.tex`:
   `fig_hw_photos` (assembled dock, base electronics, breadboard prototype, SHT31/PN532 boards, labelled),
   `fig_app_screens` (home screen, guided step with coverage overlay, label OCR, product matches, labelled) and
   `fig_e5_loadcell_signal` (60 s empty-pad trace, SD 0.059 g; one real cleanser dose, 61.51 to 61.18 g).
   Signal data: `report/data/sig_data.json` (1 Hz medians from the weights table). Photos are read from a folder
   passed on the command line and are not committed.
   **Why:** the report had no photos of the real hardware or app, and the signal processing had no figure.
   **How checked:** compiled the report with Tectonic: 6 pages plus the cover, all eight figures render.
   `report_overleaf.zip` holds `main.tex` and `figures/` for upload to Overleaf.
   Also `fig_wiring` (run with `--wiring`): the dock circuit drawn from `firmware/config.py` pins, for Appendix A.
   **Report:** Figs. 1, 3, 4 and 9 (appendix).

## Design decisions and alternatives (for the report)

| Decision | Alternatives considered | Why this one |
|---|---|---|
| Load cell measures grams used per step, under one bottle | Whole-tray weighing; no load cell | Gives a measured dose to compare with the recommended dose; one bottle keeps the mechanics simple |
| …then the load cell became a weigh station every product visits | One fixed bottle on the scale | Grams for every product in the routine, not just one; dosing logic on the server, so it can be tested |
| Rule-based routine selection with weather/UV/indoor humidity | Claude picks daily; fixed manual plans | Explainable, free, instant, every choice has a reason; easy to evaluate |
| Collection runs as a logon scheduled task with a self-restarting supervisor | Leave a terminal open; Windows service (needs admin) | No admin rights needed; survives closed terminals and crashed parts; the week of data no longer depends on a session |
| Weather follows the phone via iPhone Shortcuts over Tailscale | Log only when the app is opened; Google Timeline import; move the home logger | Automatic and works away from home; keeps the fixed home series intact for analysis; positions rounded in the public dataset |
| Eye products are their own routine step | Treat eye cream as a moisturiser | It was always out-competed by the face cream and given a face-sized dose |
| Timer starts on apply and the routine waits | Timer from step start; advisory timer | Matches leave-on directions; skipping is recorded for adherence |
| Median filter at the dock, 1 Hz storage | Mean filter; store 10 Hz | Median rejects touch spikes without smearing the lift edge; 1 Hz is enough for usage events and keeps data small |
| Home Wi-Fi 2.4 GHz with LAN keep-alive | Phone hotspot; separate router | Matches real use at home; keep-alive fixes the laptop's ARP problem without admin rights |
| Open Beauty Facts for product data | Manual entry only; commercial APIs | Free, open, has ingredients and images; UPCitemdb as fallback |
| Windows OCR on the laptop by default | Claude vision; OCR on the phone | Free and fast (≈21 ms/frame), no API key; Claude vision kept as an optional upgrade |
| Word tracking across frames | Raw per-frame results | Stops flicker; same filtering ideas as the sensor pipeline |
| Local catalogue + fuzzy matching | Online keyword search only; AI matching | Tolerates OCR errors, works offline, fast, explainable, no running cost |
| Parse brand/name, then "add from label" below 0.75 | Always show the top matches; require Claude | Open databases miss products; a confident wrong answer is worse than an honest "not found" |
| Span once + automatic zero tracking + Zero/Calibrate in the app | Calibrate over USB each time; manual zero only | Matches kitchen scales; doses are differential so zero drift cancels; works away from the laptop |
| One product per step, at most 5 per routine; same-type products take turns | Up to 2 serums/eye products, no cap | Dermatology guidance (AAD, Cleveland Clinic): short routines, one serum at a time; 6–9 products was too many and slow |
| Show where to apply (mask) before touching | Warn only on touching eyes/lips | The user's test: warnings came too late; a mask is understood at a glance |
| Scale offline: the face touch is the 'dispensed' signal | Ready button per product | No taps with product on the hands; Ready kept as a late fallback |
| Dock power on/standby decided by the laptop, sent in upload replies | Fixed schedule on the dock; deep sleep with timer wake; hardware power switch | Wakes within 30 s when the app opens; temperature series stays continuous; no extra hardware; rule is testable on the server |
| A thumbs-up to the camera moves the routine on; weight + NFC must agree before a dose counts | Tapping the phone with wet hands; weight alone | Hands are wet or creamy mid-routine; weight alone confused bottles and drift (test video 3) |
| Before/after photos taken automatically when the face is still, frontal and hands-free; stored on the laptop only | A photo button; cloud storage; every frame | No taps; comparable framing day to day; face photos are sensitive, so local, key-protected, excluded from the dataset, with an off switch |
| Whole routine in one guided mirror view, advancing on its own | Separate step page with Apply/Done buttons | The user's phone test: too many screens and taps; hands are busy with product |
| Apply camera in the routine shows only an instruction and a soft sheen; numbers stored, not shown | Show the % and dots as in the prototype | Feels like a product, not a lab tool; data still complete for analysis |
| Store the method version with every derived value | Recompute everything with the latest rules | Thresholds keep changing; old and new results stay comparable and recomputable |
| Coverage from fingertip-to-face landmarks (MediaPipe, in the browser) | See the product on the skin; time-only "face in frame"; send frames to the laptop | Works for clear products; spatial coverage not just time; private and offline; a stand-alone demo first keeps the live collector safe |

## Problems met and how they were solved

| Problem | Cause | Fix |
|---|---|---|
| ESP32 and phone couldn't reach the laptop | Laptop Wi-Fi adapter not answering ARP | `scripts/lan_keepalive.py`; ESP32 power saving off |
| zxing-cpp wouldn't install | No wheel of the latest version for Python 3.10 | Pinned zxing-cpp 2.3.0 |
| Windows OCR call failed from Python | winrt `DataWriter()` needs a stream argument | `DataWriter(InMemoryRandomAccessStream)` |
| No feedback when photographing a label | Phone camera app is a black box | Live in-app camera with word boxes |
| Highlighted words flickered | Each frame read independently | Word tracker (persistence, smoothing, voting) |
| One misread word broke the product search | Online search needs every word | Local catalogue with fuzzy closest-match |
| Products missing ingredients/picture in every database | Crowd-sourced data is incomplete | Web auto-complete with sources; own photo as picture |
| "Dock offline" shown while the dock was sending data | Online status only came from LED-cue polls, which stopped without LEDs | Any upload marks the dock as seen; 15 s window |
| Queued dock samples all stamped with the upload time | `timestamp` is the server receive time | Dataset uses `sampled_at` (dock NTP time) |
| iPhone shortcut "worked" (checkmark) but saved nothing | Shortcuts hides HTTP errors; the API key header value was empty | Server logs each location request with the reason (key never logged) |
| Being at home counted as "out" | Home was the weather logger's point, 2.1 km away | Home from the git-ignored `.home`, set from the phone at home |
| Dock and weather silent for ~2 days mid-week | Laptop lid closed (Modern Standby); dock server alive but not listening after sleep | Supervisor checks the ports and restarts hung servers; lid close set to "do nothing" on mains; missed weather slots backfilled from Open-Meteo history (marked) |
| Almost no data for the week (≈1 day in 7) | Server only ran inside a terminal/Claude Code session, which was stopped on low memory | Logon scheduled task + supervisor loop; `collection_status.py` to check coverage daily |
| Face coverage filled after one light dab | Small hand-picked cheek patches; touch radius half a patch; one frame counted; pinched fingers counted | Areas from the canonical face model, radius = mesh spacing, 3-frame debounce, pinch gate; checked by replaying the recording |
| Drinking from a glass counted as face coverage | Hand and glass in front of the face overlap it in 2-D | "Holding" gate (hand looks big and grips, measured on recordings) + count only while recording / in the apply step |
| Palm press rejected as "holding"; overlay lagged | Face width shrank when the head turned; both models every frame (~11 frames/s) | 3-D face width; face model every 2nd frame (21–27 frames/s) |
| Phone camera stuck on "Starting the front camera…" | Waited on `video.play()`, which can stay pending on iPhone | Wait for the first frame (max 4 s) instead; errors from the phone go to client.log |
| Routine needed many taps and three screens per product | Step page, camera and timer were separate | One guided mirror view that moves on by itself from the scale and the tracker |
| Two eye creams and 6 products in one morning | Up to two per step, no total cap | One per step, cap of 5, products take turns |
| Keep-off warning only after touching the lips/eyes | Warnings came from touches | Mask with red keep-off areas from the start of each product |
| Ready/Done tapped on every product | Scale offline (dock on battery) and a strict auto-finish | Face touch = dispensed; more forgiving auto-finish; Done is a small link |
| Dock shown offline on battery | HX711 wire loose after moving the dock: almost no weights, so the 15 s check failed | Reseated wires; diagnosed from raw counts (near-all-ones) and the seq gaps |
| Phone moved on with cleanser still on the face; "Bottle lifted" for 1½ min; phantom doses at Start | No rinse stage; 30 s look-back saw the previous bottle; a drifted empty pad looked like a dose; NFC never required | Rinse/pat stages; readings count only after the pad is clear (or the step's tag is read); 15 g minimum bottle; tagged bottles need their tag, with "Use it anyway" |
| Dock silent for an hour in standby | I2C sensors lost power (loose wire); standby only sends temperature, and the mode only arrives in upload replies | Fail-safe wake after 120 s without an upload; no standby while the temperature sensor fails; no Wi-Fi modem sleep |
| Apply camera kept saying "Put the bottle down" | A brief grip while reaching or dispensing looks like holding | Only warn after 1.5 s of holding away from the face |
| Correctly read label still gave wrong products | Product missing from Open Beauty Facts; brand/name/small print not separated | Brand/name parser; "Not in the database → add from label" |
| Thumbs-up never registered on the phone (test video 5) | MediaPipe x/y are normalised to width/height separately; on a portrait camera the thumb measured < half its length against a sideways fist; plus the near-face rule rejected thumbs beside the chin | Scale x by the aspect before measuring; near-face rule only on product steps, 10 % margin; real-hand regression test |

## Video shot list (ideas)

1. Dock hardware: SHT31, PN532, load cell under a bottle, ESP32 wiring.
2. Live data arriving: indoor vs outdoor readings (dashboard), weight trace showing a lift and return.
3. Phone: "Scan product" on a bottle with a barcode → stops by itself, product filled in with dose and ingredients.
4. Same button on a bottle without a usable barcode → words light up, take photo, product found (or added from the label and auto-completed from the web).
5. Routine: Today shows the automatic line-up with reasons (mention the weather) → Start → put the bottle on the pad, dispense, watch the gauge reach the target → put it back → "Leave it on" countdown → summary with the adherence score → questionnaire.
6. Coverage demo: face areas fill in as fingertips pass over them; Record → apply moisturiser → Stop → the saved CSV.
7. Analysis: indoor/outdoor cross-correlation, daily cycle, planned vs measured dose.

---

## How to add an entry

For every change to the system, add a numbered item under today's date in the timeline with:
- **What** changed (files, endpoints, tables),
- **Why** (the problem it solves),
- **How it was checked** (tests, measurements, a live run),
- optional **Report/Video** note on how to use it.
Update "System at a glance", the decision and problem tables, and the test count when they change.
