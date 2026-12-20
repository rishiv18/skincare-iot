# Development log — Smart Skincare Dock

A running record of how the system evolved: what changed, why, how it was checked, and what it is worth
showing in the report and video. Newest entries are at the bottom of the timeline. Every change to the
system gets an entry here (see "How to add an entry" at the end).

Related documents:
- Design spec: `docs/superpowers/specs/2026-11-14-skincare-dock-design.md`
- Stage 1 plan: `docs/superpowers/plans/2026-11-14-stage1-routine-loop.md`
- Setup, API and usage: `README.md`

---

## System at a glance (as of 2026-12-20)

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

## Timeline

### 2026-10-26 — Initial sensing tests
*(reconstructed from the README progress log and file dates)*
- ESP32 + SHT31 posting indoor readings; `weather_logger.py` logging Open-Meteo outdoor weather.
- First data: 17 indoor readings (avg 28.6 °C / 53.6 % RH), 18 outdoor (avg 9.7 °C / 70.7 % RH).
- `scripts/daily_commit.ps1` and `scripts/update_progress.py` added to commit data and update the README daily.
- Helper scripts: `check_data.py`, `check_weather.py`, `export_data.py`, `dashboard.py` (Streamlit).

### 2026-11-14 — Design and Stage 1 plan
- Wrote the prototype design (`docs/superpowers/specs/...design.md`): intent, marking alignment, staged goals,
  data model, routine state machine, firmware plan, metrics, testing.
- Wrote the Stage 1 implementation plan (routine loop).
- **Report:** the "Approaches considered" and "Marking alignment" sections of the spec are ready-made material
  for the design-rationale part of the report.

### 2026-11-20 — Stage 1: server, routine loop, emulator, phone app
*(reconstructed from file dates)*
- FastAPI app in `app/`: config, API-key auth, SQLite schema with versioned migrations (`PRAGMA user_version`).
- Routes: sensor ingest, catalogue (products, bottles, NFC tag pairing), routine plans, sessions,
  dock cue / device liveness, health.
- Routine state machine (`app/routine.py`) with routine-aware NFC scans.
- `tools/dock_emulator.py`: software stand-in for the ESP32 — the design-stage emulation the coursework rewards.
- Phone web app (`static/`) with a working login screen.
- **Video:** the emulator is a good way to show the routine loop without hardware.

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

**Tests:** 236 passing (`.venv\Scripts\python -m pytest -q`).

**Data in the database at end of day:** 501 indoor readings, 185 weather readings, 4,114 weight samples,
29 scans, 8 products / 8 bottles, 0 usage events (load cell not yet calibrated).

**Still to do:** calibrate the load cell (tare, then a known mass); test an NFC tap and a full routine on the
hardware; permanent ARP fix on the laptop; mark duplicate old products as finished.

---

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
| Apply camera kept saying "Put the bottle down" | A brief grip while reaching or dispensing looks like holding | Only warn after 1.5 s of holding away from the face |
| Correctly read label still gave wrong products | Product missing from Open Beauty Facts; brand/name/small print not separated | Brand/name parser; "Not in the database → add from label" |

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
