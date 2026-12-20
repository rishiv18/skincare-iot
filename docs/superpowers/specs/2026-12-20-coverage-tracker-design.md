# Hand-on-face coverage tracker (laptop demo): design

## Intent
Show, in the submission video, the camera half of the routine sensing working: the webcam sees the face and
hands, works out which parts of the face the fingers have covered, and records it as a time series. It's a
stand-alone proof of concept now; the same code moves into the phone's routine screen later.

## Goals
- Live mirrored webcam with face areas outlined and filling in as fingertips pass over them.
- Coverage % per area and overall, live.
- A scrolling chart of coverage and hands-on-face over time.
- Record / Stop: each session is saved as CSV in `dataset/coverage/` for the report's analysis.
- Works offline once set up (no Wi-Fi needed while filming).

## Non-goals
- Not part of the phone app or dock server yet; no database changes.
- No before/after photos, routine steps or load-cell link in this version.

## Anti-goals
- Must not touch or restart the running collector.
- No face images are saved, only numbers.

## Approaches
- **A (chosen): stand-alone folder, own tiny server on localhost:8600, CSV files.** Keeps live collection safe.
- B: page on the existing dock server saving to SQLite. Rejected for now: schema change and restart of the
  live collector the day before the deadline.

## How it works (builder's calls, marked as mine)
- `coverage/` folder: `index.html`, `app.js`, `app.css`, `serve.py` (Python stdlib only, binds 127.0.0.1:8600,
  serves the folder and accepts `POST /save` to write the session files), `vendor/` (MediaPipe Tasks Vision
  bundle + WASM) and `models/` (face and hand landmarker models), fetched once by `coverage/setup.py`.
- Tracking: MediaPipe Face Landmarker (478 points) and Hand Landmarker (2 hands) in the browser, on the GPU.
- Areas (my call): forehead, left cheek, right cheek, nose, chin; each defined by a set of face-mesh points.
- Coverage (my call): an area's points are "covered" once a fingertip (index, middle or ring) has come within a
  small radius of them, scaled to face width. Area % = covered points / points in the area; overall % = all
  covered points / all area points. This is spatial coverage, not just time spent.
- Also logged: dwell time per area (seconds a fingertip was over it) and how many hands are on the face.
- Limitation to state in the report: it is 2-D; a hand hovering just in front of the face counts as touching.
- Files per session: `coverage_<start>.csv` (about 15 rows/s: time, face found, hands on face, active area,
  per-area %, overall %) and `coverage_<start>.json` (summary: duration, final % and dwell per area).

## Left to the builder
Exact landmark sets, radius, colours, chart styling.
