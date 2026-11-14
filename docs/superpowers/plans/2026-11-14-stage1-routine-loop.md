# Stage 1 — Routine Loop Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the tag-assignment prototype into a working routine loop. The
phone starts an AM/PM routine, the server tracks steps, NFC taps (real or
emulated) select products, the app confirms or skips each step, and the
dock polls for the LED cue. The login screen also gets fixed.

**Architecture:** `server.py` becomes a thin shim over an `app/` package
built with an app factory (`create_app()`). SQLite is migrated in place
using `PRAGMA user_version`. All state changes go through one module
(`app/routine.py`), and the routes stay thin. The phone UI is plain HTML,
CSS and JS served by FastAPI. `tools/dock_emulator.py` stands in for the
ESP32 until stage 2.

**Tech Stack:** Python 3.10, FastAPI 0.162, pydantic 2, sqlite3 (stdlib),
uvicorn, pytest + httpx (TestClient), tzdata (Windows needs it for
`zoneinfo`), and vanilla JS.

**Spec:** `docs/superpowers/specs/2026-11-14-skincare-dock-design.md`

## Global Constraints

- Keep `uvicorn server:app` working. Keep the routes `POST /readings`, `POST /api/scans` and `PUT /api/tags/{uid}`.
- Auth: header `X-API-Key` must match env `SKINCARE_API_KEY`. If the env var is unset, protected routes return 503 `"SKINCARE_API_KEY is not set on the server"`. A wrong key returns 401.
- Timestamps: UTC ISO-8601 strings. Local dates and weeks: `Europe/London`, with weeks starting on Monday.
- LED positions: integers `0 … LED_POSITIONS-1`, where env `LED_POSITIONS` defaults to 5.
- Dock offline when no device has polled within 5 s. Sessions still in progress after 2 h become `abandoned`.
- Tag UIDs are normalised to upper-case colon-separated hex, 4–10 bytes. Reuse `normalize()` from the current `server.py`.
- An NFC tap never resolves a step. Only `complete` or `skip` from the app does.
- History is computed from the session snapshot (`session_steps`). It is never computed from the current plan.
- The migration must keep all 281 readings, 161 weather readings, 4 products and 29 scans, and must back up the DB file before migrating.
- Stage 1 doesn't touch `weather_logger.py`, `dashboard.py` or `export_data.py`. They read `readings` and `weather_readings`, whose existing columns stay as they are.
- Work happens on branch `stage1-routine-loop`. Note: `scripts/daily_commit.ps1` runs `git add -u` and commits on whichever branch is checked out.

## Review Focus

1. **Two phones, or a double-tapped button, completing the same step.** The second request must get 409 (stale revision) or the original result (same event_id). It must never advance two steps. *Test added in Task 5.*
2. **A tag re-paired to a different bottle partway through history.** Old events keep the bottle they had when captured. *Test added in Task 3.*
3. **Starting a routine with nothing scheduled today** (empty plan, or every step's weekday mask is 0 today). Return a clear 422, not an empty session. *Test added in Task 5.*
4. **A bottle in the plan that was later marked finished.** It's excluded from new sessions, and old sessions are unaffected. *Test added in Task 4.*
5. **Phone reloads mid-routine.** `GET /api/sessions/current` returns the in-progress session, and the UI resumes from it. *Test added in Task 5. Manual check in Task 8.*

---

### Task 0: Baseline commit and branch

- [ ] **Step 1:** `git add server.py static/index.html requirements.txt docs/ && git commit -m "Baseline before stage 1"`. Don't add `.venv/`. Add `.venv/` and `certs/` to `.gitignore` in the same commit.
- [ ] **Step 2:** `git switch -c stage1-routine-loop`
- [ ] **Step 3:** Append `tzdata>=2024.1` to `requirements.txt`. Create `requirements-dev.txt` containing `-r requirements.txt`, `pytest>=8`, `httpx>=0.27`. Run `.venv/Scripts/pip install -r requirements-dev.txt`. Expected: `python -c "import zoneinfo;zoneinfo.ZoneInfo('Europe/London')"` succeeds.
- [ ] **Step 4:** Commit `"Add tzdata and dev requirements"`.

### Task 1: App package, config, auth, schema + migration

**Files:**
- Create: `app/__init__.py`, `app/config.py`, `app/clock.py`, `app/db.py`, `app/auth.py`, `app/main.py`, `app/routes/__init__.py`, `app/routes/health.py`
- Modify: `server.py` (replace the whole file with `from app.main import create_app` / `app = create_app()`)
- Test: `tests/conftest.py`, `tests/test_migration.py`, `tests/test_auth.py`

**Interfaces:**
- Produces:
  - `config.get_settings() -> Settings`. A frozen dataclass with fields `db_path: str`, `api_key: str|None`, `led_positions: int`, `dock_offline_s: float = 5`, `abandon_after_s: float = 7200`, `tz: str = 'Europe/London'`, `dock_only: bool`. It reads env on every call: `SKINCARE_DB` (default `<repo>/skincare_data.db`), `SKINCARE_API_KEY`, `LED_POSITIONS`, `SKINCARE_DOCK_ONLY=1`.
  - `clock.utcnow() -> datetime` (tz-aware). Tests monkeypatch it.
  - `clock.iso(dt) -> str`.
  - `db.connect(path) -> sqlite3.Connection`, with row_factory Row, `PRAGMA foreign_keys=ON`, and `isolation_level=None` so the caller issues `BEGIN IMMEDIATE`.
  - `db.init_db(path) -> None`, which migrates to `SCHEMA_VERSION = 1`.
  - `db.transaction(conn)`, a context manager running `BEGIN IMMEDIATE` … `COMMIT`/`ROLLBACK`.
  - `auth.require_key` FastAPI dependency.
  - `main.create_app() -> FastAPI`. Calls `init_db` and stores settings on `app.state.settings`.
  - `normalize_uid(uid: str) -> str` lives in `app/db.py`. Ported from `server.py`, raising `ValueError`. Routes turn that into 422.

Schema v1: the tables and columns are exactly as listed in the spec's "Data model" and in Clarified rules. Concrete names:
`products(id, barcode, brand, name, variant, category, size, instructions, source, source_url, retrieved_at, user_overrides TEXT DEFAULT '[]', created_at)`,
`bottles(id, product_id→products, led_position NULL, opened_on, labelled_date, status CHECK IN ('active','finished','discarded') DEFAULT 'active', created_at)`,
`tag_pairings(id, tag_uid, bottle_id→bottles, paired_at, unpaired_at NULL)` with a partial unique index on `tag_uid WHERE unpaired_at IS NULL` and another on `bottle_id WHERE unpaired_at IS NULL`,
`routine_steps(id, routine CHECK IN ('AM','PM'), position, bottle_id, required INT, days TEXT CHECK(days GLOB '[01][01][01][01][01][01][01]'), timer_seconds NULL)`,
`plan_versions(id, routine, effective_from, steps TEXT)`,
`sessions(id TEXT PK, routine, local_date, started_at, ended_at, plan_snapshot TEXT, current_index INT, revision INT, outcome CHECK IN ('in_progress','complete','partial','abandoned'))`,
`session_steps(id INTEGER PK, session_id, position, routine_step_id, bottle_id, required, timer_seconds, status CHECK IN ('pending','selected','completed','skipped') DEFAULT 'pending', started_at, selected_at, resolved_at)`,
`events(id INTEGER PK, event_id TEXT UNIQUE, type, event_time, received_at, session_id, step_id, device_id, tag_uid, bottle_id, revision, accepted INT, reason, response TEXT)`.
`response` stores the JSON returned the first time, so duplicate `event_id`s replay it.
`devices(device_id PK, last_seen, last_cue_revision)`.
On `readings`, add `sample_id TEXT`, `seq INT`, `sampled_at TEXT`, `received_at TEXT`, `time_quality TEXT`, plus a unique index on `sample_id`.

Migration v0→1:
1. Copy the DB file to `<db>.backup-v0`.
2. If `products` has a `uid` column, rename it to `legacy_products`.
3. Create the new tables.
4. For each legacy product, insert a product, then a bottle with `led_position` = its alphabetical index if under `LED_POSITIONS`, else NULL. Then insert a pairing.
5. Seed the plans. Order by category rank `{'Cleanser':0,'Toner':1,'Serum':2,'Moisturiser':3,'Sunscreen':4,'Other':5}`, then by name. A product goes in AM if its routine is in (AM, Both), and in PM if its routine is in (PM, Both) and it isn't Sunscreen. Every step is required, `days='1111111'`, with no timer. Write one `plan_versions` row per routine.
6. Backfill `readings`: `sampled_at = received_at = timestamp`, `time_quality='server'`.
7. Keep `scans` and `settings` untouched.

- [ ] **Step 1: Write failing tests.**
  - `conftest.py`: fixture `client(tmp_path, monkeypatch)` sets `SKINCARE_DB` to a tmp file and `SKINCARE_API_KEY='test-key'`, then yields `TestClient(create_app(), headers={'X-API-Key':'test-key'})`. Fixture `real_db_copy(tmp_path)` copies `skincare_data.db`.
  - `test_migration.py`:
    - `test_migrates_real_db`: counts are readings 281, weather_readings 161, products 4, bottles 4, open tag_pairings 4, legacy scans 29. `PRAGMA user_version` == 1. The backup file exists.
    - `test_seeded_plans`: the AM plan's bottles in position order are Cleanser (CeraVe), toner, then the two moisturisers by name. PM is the same set, with no sunscreen.
    - `test_init_is_idempotent`: a second `init_db` changes no counts and creates no second backup.
    - `test_fresh_db`: an empty path gives schema v1 with empty tables.
  - `test_auth.py`:
    - `test_health_ok`: `GET /api/health/auth` → 200 `{'ok': True, ...}`.
    - `test_wrong_key`: → 401.
    - `test_key_unset`: delete the env var → 503, with detail text exactly matching the Global Constraints.
    - `test_dock_only_blocks_ui_routes`: with `SKINCARE_DOCK_ONLY=1`, `GET /api/health/auth` → 403 and `GET /api/dock/cue` → not 403. Mark it `xfail` until Task 6 adds the route.
- [ ] **Step 2:** `.venv/Scripts/python -m pytest tests -q` → fails with an ImportError.
- [ ] **Step 3:** Implement the files above. Dock-only mode is middleware in `create_app`. When `settings.dock_only`, allow only `/readings`, `/api/readings/batch`, `/api/scans` and `/api/dock/cue`, and return 403 for everything else. `GET /` serves `static/index.html` with `Cache-Control: no-store`, and mounts `/static`.
- [ ] **Step 4:** Run the tests. Expected: all pass (the dock-only test xfails).
- [ ] **Step 5:** Commit `"Add app package with schema v1 migration and auth"`.

### Task 2: Sensor ingest

**Files:** Create `app/routes/ingest.py` (readings part). Test: `tests/test_readings.py`.

**Interfaces:** `POST /readings` keeps its current body `{device_id, temperature, humidity}`. It now fills `received_at = sampled_at = timestamp` and sets `time_quality='server'`.
`POST /api/readings/batch` takes the body `{device_id, samples: [{sample_id: str(1..120), seq: int, sampled_at: str|null, temperature: -45..130, humidity: 0..100, time_quality: 'synced'|'uncertain'}]}`, with 1–500 samples. It returns `{saved: int, duplicates: int}`. A null `sampled_at` stores `received_at` and forces `time_quality='uncertain'`.

- [ ] **Step 1:** Tests:
  - `test_legacy_reading_saved`: the response contains `saved: True`, and the row has `time_quality=='server'`.
  - `test_batch_dedupes`: post the same 3 samples twice → `{saved:3,duplicates:0}` then `{saved:0,duplicates:3}`.
  - `test_batch_null_time_is_uncertain`.
  - `test_batch_rejects_501` → 422.
- [ ] **Step 2:** Run → fail.
- [ ] **Step 3:** Implement. Use `INSERT OR IGNORE`, and count the duplicates from `changes()`.
- [ ] **Step 4:** Run → pass.
- [ ] **Step 5:** Commit `"Add batch reading ingest with dedup"`.

### Task 3: Catalogue — products, bottles, tag pairing

**Files:** Create `app/catalogue.py` (queries) and `app/routes/catalogue.py`. Test: `tests/test_catalogue.py`.

**Interfaces:**
- Produces:
  - `catalogue.resolve_tag(conn, uid) -> sqlite3.Row|None`. Returns the active bottle joined with its product, via the open pairing.
  - `catalogue.bottle_view(conn, bottle_id) -> dict`. Keys: `{bottle_id, product_id, name, brand, category, variant, size, led_position, status, tag_uid}`.
- Routes:
  - `GET /api/products` → list of products, each with its bottles (`bottle_view`).
  - `POST /api/products` with `{name (1..120, required), brand, category, variant, size, instructions, barcode}` → product.
  - `PATCH /api/products/{id}` (partial). Field names the user edits are added to `user_overrides`.
  - `POST /api/bottles` with `{product_id, led_position|null, opened_on|null}` → `bottle_view`.
  - `PATCH /api/bottles/{id}` with `{led_position, status, opened_on, labelled_date}`.
  - `PUT /api/bottles/{id}/tag` with `{uid}`. Closes any open pairing on that uid and on that bottle (`unpaired_at=now`), then opens a new one.
  - Legacy `PUT /api/tags/{uid}` with `{name, brand, category, routine}`. If the uid is already paired, it updates that bottle's product fields. Otherwise it creates a product, a bottle and a pairing. It returns `{saved: True, bottle: bottle_view}`. `routine` is accepted and ignored, since the plan is now the source of truth.
- Validation: `led_position` must be in range, and unique among active bottles (409 if taken). A bottle whose `status != 'active'` closes its open pairing.

- [ ] **Step 1:** Tests:
  - `test_create_product_and_bottle`.
  - `test_led_position_out_of_range_422`.
  - `test_led_position_conflict_409`.
  - `test_pair_tag_then_resolve`.
  - `test_repair_tag_moves_to_new_bottle`: pair uid to A, then to B → `resolve_tag` gives B, and A has no open pairing.
  - `test_legacy_put_tags_creates_then_updates`.
  - `test_finishing_bottle_unpairs`.
  - `test_user_overrides_recorded`.
  - Review Focus #2, `test_history_keeps_bottle_at_capture`: insert an event with `bottle_id=A`, re-pair the tag to B, and assert the event row still has A. (The direct insert stands in until Task 5's scan path. Task 5 repeats this through the API.)
- [ ] **Step 2:** Run → fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → pass.
- [ ] **Step 5:** Commit `"Add products, bottles and tag pairing"`.

### Task 4: Routine plans

**Files:** Create `app/plans.py` and `app/routes/plans.py`. Test: `tests/test_plans.py`.

**Interfaces:**
- Produces:
  - `plans.due_steps(conn, routine: str, local_date: date) -> list[dict]`. Each dict has `{routine_step_id, position, bottle_id, required, timer_seconds}`. The list is ordered, and includes only active bottles whose `days[local_date.weekday()] == '1'`.
  - `plans.local_today(settings) -> date`.
- Routes:
  - `GET /api/routines/{AM|PM}` → `{routine, steps: [{id, position, bottle: bottle_view, required, days, timer_seconds}]}`.
  - `PUT /api/routines/{AM|PM}` with `{steps: [{bottle_id, required=True, days='1111111', timer_seconds=None (1..3600)}]}`. Replaces the routine's steps (positions = list order) and inserts a `plan_versions` row with `effective_from=now`. Returns the same shape as GET.
  - `GET /api/today` → `{local_date, AM: [...due steps with bottle_view], PM: [...]}`.
- Validation: 422 for an unknown or inactive bottle, a bottle listed twice in one routine, or a malformed `days`.

- [ ] **Step 1:** Tests:
  - `test_put_replaces_and_versions`: 2 PUTs → 2 `plan_versions` rows, and GET shows the second.
  - `test_due_steps_respects_weekday_mask`: freeze `local_today` to a Monday, with a step `days='0111111'` → excluded.
  - `test_duplicate_bottle_422`.
  - Review Focus #4, `test_finished_bottle_not_due`.
- [ ] **Step 2:** Run → fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → pass.
- [ ] **Step 5:** Commit `"Add routine plans with versioning"`.

### Task 5: Session state machine + routine-aware scans

**Files:** Create `app/routine.py` (all state transitions) and `app/routes/sessions.py`. Modify `app/routes/ingest.py` (scans). Test: `tests/test_sessions.py`.

**Interfaces:**
- Produces:
  - `routine.session_state(conn, settings) -> dict|None`, the shape shared by the phone and the cue:
    ```
    {session_id, routine, outcome, revision, index, total,
     current: {step_id, position, required, timer_seconds, status, started_at,
               selected: bool, bottle: bottle_view} | null,
     last_tap: {result: 'match'|'wrong'|'unknown', at, bottle: bottle_view|null} | null,
     steps: [{step_id, position, name, status, required}]}
    ```
  - `routine.expire_stale(conn, settings) -> None`. Marks sessions in progress for longer than `abandon_after_s` as `abandoned`. Called at the start of every routine and cue request.
  - `routine.apply_tap(conn, settings, *, event_id, device_id, uid, session_id=None, step_id=None, revision=None, event_time=None) -> dict`.
- Routes:
  - `POST /api/sessions` with `{routine: 'AM'|'PM', event_id}`:
    - Returns 201 `{session: state}`.
    - If a session is already in progress, returns 200 with that session, whatever the requested routine.
    - If nothing is due, returns 422 `"Nothing is scheduled for this routine today"`.
    - On success: snapshot `due_steps` into `plan_snapshot` and `session_steps`, set step 0's `started_at`, and `revision=1`.
  - `GET /api/sessions/current` → `{session: state|null, dock_online: bool}`.
  - `POST /api/sessions/{sid}/steps/{step_id}/{action}` with action `complete|skip` and body `{event_id, revision}`:
    - A duplicate `event_id` returns the stored `response`.
    - Returns 404 for an unknown session, and 409 `{detail, session: state}` when the session isn't in progress, the step isn't current, or the revision ≠ the current revision.
    - On success: set the step status and `resolved_at`, advance `current_index`, set the next step's `started_at`, and `revision += 1`. After the last step, set `outcome` (`complete` if every required step is `completed`, else `partial`) and `ended_at`.
  - `POST /api/sessions/{sid}/abandon` with `{event_id}` → outcome `abandoned`.
- `POST /api/scans` body adds optional `session_id`, `step_id`, `revision`, `event_time`. Response: `{saved, duplicate, result, bottle, session}`, where `result` is one of `match|wrong|unknown|idle|stale`.
  - No session in progress → event type `nfc_idle`, result `idle`.
  - A session in progress, with a supplied `session_id`/`step_id` that doesn't match the current ones → event type `nfc_late`, `accepted=0`, reason `other_session`/`stale_step`, result `stale`, and nothing changes.
  - Otherwise, the tag resolves to the current step's bottle → type `nfc_select`, the step gets status `selected` and `selected_at`, result `match`.
  - A different bottle → `nfc_wrong`, result `wrong`.
  - An unpaired tag → `nfc_wrong` with reason `unknown_tag`, result `unknown`.
  - Every accepted tap bumps `revision` and sets `last_tap`.
  - Each event and its state change happen inside a single `db.transaction`. Every event stores `bottle_id` as resolved at that moment.
- `GET /api/scans/latest` → the latest `nfc_*` event `{tag_uid, at, bottle: bottle_view|null}`. The Products screen uses it to pair new tags.

- [ ] **Step 1:** Tests, with a helper `make_plan(client, n=3)` that creates n paired bottles (uids `04:00:00:0n`) and an AM plan:
  - `test_start_returns_first_step` (revision 1, index 0, total 3).
  - `test_start_twice_returns_same_session`.
  - Review Focus #3, `test_start_nothing_due_422`.
  - `test_tap_match_selects_without_advancing`.
  - `test_tap_wrong_bottle_keeps_step`.
  - `test_tap_unknown_tag`.
  - `test_complete_without_tap_allowed` (`selected` false, status completed).
  - `test_skip_then_complete_gives_partial` (3 required: complete, skip, complete → outcome `partial`).
  - `test_all_complete_gives_complete`.
  - Review Focus #1, `test_duplicate_event_id_replays`: the same `event_id` twice → identical body, and only one step advanced.
  - Review Focus #1, `test_stale_revision_409`: two completes carrying the same revision but different event_ids → the second gets 409 and the index advanced once.
  - `test_late_tap_other_session_stored_not_applied` (`accepted=0`, revision unchanged).
  - `test_abandon_after_2h` (monkeypatch `clock.utcnow` +2h1m → `GET current` returns null, and the session row is `abandoned`).
  - `test_history_uses_snapshot`: edit the plan mid-session → the session's steps are unchanged.
  - Review Focus #5, `test_current_returns_in_progress`.
  - `test_tag_repair_keeps_event_bottle` (through `/api/scans`).
- [ ] **Step 2:** Run → fail.
- [ ] **Step 3:** Implement. Routes only parse input and call `routine.*`. 409 bodies include the fresh state so the phone can re-render.
- [ ] **Step 4:** Run → pass.
- [ ] **Step 5:** Commit `"Add routine session state machine and routine-aware scans"`.

### Task 6: Dock cue and device liveness

**Files:** Create `app/routes/dock.py`. Test: `tests/test_dock.py`.

**Interfaces:** `GET /api/dock/cue?device_id=…` (1..100 chars). It upserts `devices.last_seen`, runs `expire_stale`, and returns:
```
{revision, session_id|null, step_id|null,
 state: 'idle'|'guide'|'selected'|'wrong'|'done',
 led_position: int|null, expires_in_s: 5, server_time}
```
The rules for `state`:
- `guide`: the current step is `pending`.
- `selected`: the current step is `selected`.
- `wrong`: `last_tap.result in (wrong, unknown)` within the last 3 s.
- `done`: the session ended within the last 5 s.
- `idle`: otherwise.

`led_position` is the current bottle's position, or null. `revision` is the session's revision (0 when idle). `dock_online` in `/api/sessions/current` is true if any `devices.last_seen` is within `dock_offline_s`.

- [ ] **Step 1:** Tests:
  - `test_idle_cue`.
  - `test_guide_cue_points_at_first_bottle`.
  - `test_cue_follows_complete` (the position changes and the revision increases).
  - `test_wrong_tap_cue_then_reverts` (monkeypatch the clock +4 s → back to `guide`).
  - `test_done_cue_after_last_step`.
  - `test_dock_online_flag` (no poll → false, poll → true, clock +6 s → false).
  - Remove the xfail from `test_dock_only_blocks_ui_routes`.
- [ ] **Step 2:** Run → fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run the full suite → pass.
- [ ] **Step 5:** Commit `"Add dock cue endpoint and liveness"`.

### Task 7: Dock emulator

**Files:** Create `tools/dock_emulator.py`. Test: `tests/test_emulator.py`.

**Interfaces:**
- `DockEmulator(base_url: str, api_key: str, device_id='emulator-01', transport=None, insecure=False)`.
- `transport(method, path, json|None, params|None) -> dict`. It defaults to a urllib implementation (stdlib only, sending the `X-API-Key` header; `insecure` uses an unverified SSL context for the mkcert/self-signed cert).
- Methods:
  - `poll_cue() -> dict` (it remembers the last cue).
  - `tap(uid) -> dict`. Sends `event_id = f'{device_id}-{boot_id}-{seq}'` and echoes the last cue's `session_id`/`step_id`/`revision`, as the firmware will.
  - `send_reading(t, h) -> dict` (batch route, one sample).
  - `render(cue) -> str`. Draws an ASCII strip of `LED_POSITIONS` cells, e.g. `[ ][*][ ][ ][ ]  guide`.
- CLI: `python tools/dock_emulator.py --url https://<host>:8443 --key … [--insecure] [--interval 0.75]`. A background thread polls and prints `render()` whenever the revision or state changes. Commands on stdin: `tap <uid>`, `read <t> <h>`, `quit`.

- [ ] **Step 1:** Tests, with a transport adapter wrapping `TestClient`:
  - `test_emulator_full_routine`: `make_plan` (3 bottles), start via API, emulator polls → the strip lights position 0. Emulator taps the right uid → result `match`. Complete via API → the emulator's next poll lights position 1.
  - `test_emulator_tap_echoes_session`.
  - `test_render_strip`.
- [ ] **Step 2:** Run → fail.
- [ ] **Step 3:** Implement.
- [ ] **Step 4:** Run → pass.
- [ ] **Step 5:** Commit `"Add dock emulator"`.

### Task 8: Phone UI with working login

**Files:**
- Replace: `static/index.html`
- Create: `static/app.css`, `static/app.js`
- Test: `tests/test_static.py`, plus the manual checklist below

**Interfaces:** Consumes the routes from Tasks 1–6. Keep the existing palette (`#f4f2ec` background, `#244e43` primary, `#203a35` text) and add dark-mode tokens. Mobile-first, and usable one-handed at 375 px.

Screens (a bottom tab bar after login):
1. **Login.**
   - Fields: an API key field (password), a "Remember on this device" checkbox, and a Connect button.
   - On Connect, call `GET /api/health/auth`. Show the matching message:
     - 401 → "That key doesn't match the server."
     - 503 → "The server has no key set — start it with SKINCARE_API_KEY."
     - fetch TypeError → "Can't reach the server at <origin>."
   - On success, store the key in `localStorage` if "Remember" is ticked, otherwise in `sessionStorage`. Wrap every storage access in try/catch.
   - On load, try the stored key automatically.
   - Any 401 later clears the key and returns to Login with "Your key was rejected — sign in again."
   - Log out (in the header) clears both storages.
2. **Today.** AM and PM cards, each listing the due products in order with their LED position, plus a Start button. Show "Nothing scheduled" when empty. If a session is in progress, show "Resume" instead.
3. **Routine.**
   - Shows step n of m, a product card (name, brand, category, LED position), and a required/optional badge.
   - A countdown when `timer_seconds` is set. It's local, and starts from the step's `started_at`.
   - A tap banner: green "Recognised" for `match`; amber "That's <name> — this step is <name>" for `wrong`; "Unknown tag" for `unknown`.
   - Complete and Skip buttons, which send `event_id = crypto.randomUUID()` and the current revision. On 409, re-render from `session` in the body and show "Updated from another device".
   - A dock-offline banner when `dock_online` is false.
   - Polls `/api/sessions/current` every 1 s while this screen is visible (pause on `visibilitychange`).
   - The end screen shows the outcome and the completed/skipped counts.
4. **Products.**
   - A list of products with their bottles: LED position, tag uid, status.
   - Add product (form).
   - "Pair tag": shows `GET /api/scans/latest` live (1 s poll) and asks the user to tap the bottle's tag on the dock. On confirm, it calls `PUT /api/bottles/{id}/tag`.
   - Edit LED position, and mark a bottle finished or discarded.
5. **Plan.** An AM/PM switcher. An ordered list with up/down buttons, a required toggle, weekday chips (M T W T F S S → `days`), a timer seconds field, and an "add bottle" select. Save sends PUT.

- [ ] **Step 1:** Tests:
  - `test_index_served_no_store`.
  - `test_static_assets_served` (`/static/app.js`, `/static/app.css` → 200).
- [ ] **Step 2:** Run → fail.
- [ ] **Step 3:** Implement the UI.
- [ ] **Step 4:** Run the tests → pass. Then run the manual checklist with the server and emulator running:
  - wrong key, unset key and stopped server each show their own message
  - Remember on: reload stays signed in; Remember off: a new tab asks again
  - Log out works
  - full AM routine with emulator taps: match banner, wrong banner, complete without tap, skip
  - reload mid-routine resumes
  - stop the emulator → offline banner within about 5 s
  - double-click Complete advances once
  - Plan edits mid-session don't change the running session
  - check the layout at 375 px wide and in dark mode
- [ ] **Step 5:** Commit `"Rebuild phone UI with routine flow and working login"`.

### Task 9: HTTPS run scripts and README

**Files:** Create `scripts/run_server.ps1` and `scripts/make_certs.ps1`. Modify `README.md` (above the PROGRESS markers) and `.gitignore` (`certs/`).

- `make_certs.ps1`:
  - Checks for `mkcert` and prints the install command (`winget install FiloSottile.mkcert`) if it's missing.
  - Runs `mkcert -install`, then `mkcert -cert-file certs/cert.pem -key-file certs/key.pem localhost 127.0.0.1 <LAN IPv4 from Get-NetIPAddress>`.
  - Prints where the rootCA file is (`mkcert -CAROOT`) and how to install it on Android and iOS.
- `run_server.ps1`:
  - Requires `$env:SKINCARE_API_KEY`.
  - Starts the phone server, which uses HTTPS: `uvicorn server:app --host 0.0.0.0 --port 8443 --ssl-keyfile certs/key.pem --ssl-certfile certs/cert.pem`.
  - Starts the dock server, which uses plain HTTP: `SKINCARE_DOCK_ONLY=1`, `--port 8000`, as a second process.
  - Prints both URLs using the LAN IP.
- README: setup (venv, both requirements files, certs, env vars), running the server, running the emulator, running the tests, and a route table.

- [ ] **Step 1:** Run `scripts/make_certs.ps1` and `scripts/run_server.ps1`. Expected: `https://<lan-ip>:8443` loads on the phone with no certificate warning (after installing the CA), and `curl http://localhost:8000/api/health/auth` → 403 (dock-only).
- [ ] **Step 2:** Run the full test suite → all pass.
- [ ] **Step 3:** Commit `"Add HTTPS run scripts and setup docs"`.

---

Later stages each get their own plan, after this one is merged:
- stage 2: firmware and schematic
- stage 3: analysis and metrics
- stage 4: evaluation
- stage 5: barcode
