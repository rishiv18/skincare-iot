# Report figures

Made by `scripts/make_figures.py` from `skincare_data.db` (read-only). To regenerate them:

    .venv\Scripts\python scripts\make_figures.py

Each figure is one IEEE column wide, saved as both PDF (vector, use it in LaTeX) and PNG (300 dpi, use it in
Word or the video). The numbers below come from `figure_stats.json`.

## Draft captions

Rewrite these in your own words.

**Fig. E1 (`fig_e1_humidity_week`).**
- **Panels:** humidity (top) and temperature (bottom) at the dock (SHT31, 30 s, blue) and outdoors (Open-Meteo,
  15 min, dashed orange), 13–21 Dec 2026.
- **Markers:** ticks mark the start of each guided routine; triangles mark humidity spikes, where RH rises more
  than 4 %RH above its 2-hour rolling median.
- **Gaps:** these are where the dock was off or out of Wi-Fi.
- **Result:** dock humidity is only weakly correlated with outdoor humidity (r = 0.18; temperature r = −0.03;
  424 matched 15-min means). This justifies measuring the storage microclimate locally rather than inferring it
  from a weather API.

**Fig. E2 (`fig_e2_routine_fusion`).**
- **Panels:** the evening routine shown in the video, on one time axis: dock humidity (top) and load on the
  weigh pad at 1 Hz (bottom).
- **Bands:** the routine's five steps (1 cleanser, 2 vitamin C peel, 3 niacinamide, 4 eye cream, 5 moisturiser).
  The grams above each band are the dose the server computed.
- **Result:** humidity rose from a 49.4 % baseline to 65.8 % while the face was washed and rinsed at the sink.
  Each bottle placement shows as a step in the load trace.

**Fig. E3 (`fig_e3_dose_vs_target`).** Measured dose (load-cell difference before and after dispensing)
against the target dose for each product type (n = 11 dispenses).
- **Result:** doses were a median of 0.40 × target, and only 2 of 11 were within ±25 %.
- **Caveat:** targets are typical amounts per category, not personalised.

**Fig. E4 (`fig_e4_coverage_by_area`).** Share of each face area touched by the fingertips per application,
from MediaPipe face and hand tracking (n = 18 tracked applications). Each dot is one application; the bar is
the median.
- **Result:** the forehead is the most often missed area (median 5 %); the cheeks are covered best (74–81 %).
- **Note:** the right cheek is covered more than the left.

## Caveats to state in the report

- Guided routines with the camera only started on 20 Dec, so E3 and E4 are early results from about two days.
- Pre-NTP dock samples (tagged `uncertain`) are excluded.
- Correlation is computed on 15-min means, the outdoor data's resolution.
