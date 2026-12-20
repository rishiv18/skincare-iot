# Hand-on-face coverage tracker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A stand-alone laptop web app that tracks fingertips over face areas and records coverage time series.

**Architecture:** Static page + stdlib Python server in `coverage/`. MediaPipe Tasks Vision (vendored) runs in
the browser; pure coverage logic lives in `coverage/coverage.js` (UMD, node-testable); the server writes sessions.

**Tech Stack:** @mediapipe/tasks-vision 1.5.0 (face + hand landmarker, float16 models), vanilla JS, Python 3 stdlib.

**Spec:** `docs/superpowers/specs/2026-12-20-coverage-tracker-design.md`

## Global Constraints
- Server binds 127.0.0.1:8600 only; no change to the running collector, app/ or the database.
- Sessions save to `dataset/coverage/` (data/ is gitignored), files `coverage_<YYYYmmdd-HHMMSS>.csv` / `.json`.
- No images saved. Works offline after `python coverage/setup.py`.
- Areas: forehead, left_cheek, right_cheek, nose, chin. Fingertips: hand landmarks 8, 12, 16.

## Review Focus
- No face in frame: coverage must not change and rows log face_found=0.
- Face far/near the camera: touch radius scales with face width.
- Mirror view: "left cheek" means the user's left cheek, not screen-left.
- Malformed / oversized POST to /save: rejected with 400, nothing written, no path escape from a bad name.
- Recording stopped with zero rows: nothing saved, the user is told.

---

### Task 1: Coverage logic (`coverage/coverage.js`) + node test
- Produces: `REGIONS` ({name: [landmark idx]}), `FINGERTIPS=[8,12,16]`,
  `new CoverageTracker({radius=0.12})`, `.update(face, hands, tSeconds)` → `{face_found, hands_on_face, active, pct:{area:0-100}, total}`,
  `.dwell` ({area: s}), `.reset()`. face/hands are arrays of {x,y} in frame fractions; radius is a fraction of face width
  (distance between landmarks 234 and 454).
- Tests (`tests/js/coverage.test.js`, run by `tests/test_static.py`): no face → unchanged; a tip on a cheek
  point covers it and pct rises; far tip covers nothing; radius scales with face width; dwell accrues only while touching.

### Task 2: Server (`coverage/serve.py`) + pytest
- Produces: `save_session(payload: dict, out_dir: Path) -> tuple[Path, Path]` (validates: `started` matches
  `\d{8}-\d{6}`, `rows` non-empty list ≤ 200000 of dicts with the CSV columns; raises ValueError), and `main()`
  serving the folder with `POST /save` (JSON body ≤ 20 MB → 200 {csv, json} or 400).
- Tests (`tests/test_coverage_server.py`): writes both files with header; rejects bad name, empty rows, non-dict.

### Task 3: Setup + page (`coverage/setup.py`, `index.html`, `app.js`, `app.css`)
- setup.py downloads the npm tarball (bundle + vision_wasm_internal.*) to `coverage/vendor/` and both models to
  `coverage/models/`; skips files already present. vendor/ and models/ gitignored.
- Page: mirrored video + overlay (area outlines filling by %, fingertip dots), per-area bars, rolling 60 s chart
  of total % and hands-on-face, Record/Stop/Reset, status line. ~15 Hz rows while recording; Stop POSTs to /save.
- Verify: open http://localhost:8600 in Chrome, see tracking, record 10 s, file appears in dataset/coverage/.

### Task 4: Docs
- DEVLOG entry, decision row, test count; README section "Coverage tracker demo".
