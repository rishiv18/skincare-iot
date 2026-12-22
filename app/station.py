"""Weigh station: how much product has been dispensed in the current step, from the dock's 1 Hz weight series.

The scale pad is a station every product visits: put the bottle on the pad, lift it (or pump it on the pad),
dispense, and put it back. The dock only reports weights; all the logic is here so it can be tested and
re-run on stored data.

- A sample is "on the pad" above ON_G. A reading is *stable* when three consecutive on-pad samples lie within
  BAND_G of each other (their median is used), which rejects the spikes of a hand pressing a pump.
- Stable readings are grouped by bottle: after the pad has been empty, a different weight (more than
  max(5 g, 15 %) away from the last one) means a different bottle was put down.
- For the latest bottle: start_g = its first stable reading, last_g = its latest stable reading,
  dispensed = start_g - last_g.
- "returned": the bottle is back on the pad and stable after having been lifted or pumped, with at least
  MIN_DOSE_G dispensed; that is when the product counts as applied.
- A stable reading lighter than MIN_BOTTLE_G is not a bottle (an empty pad that has drifted off zero).
- clear_first (unless this step's own tag has been read): readings only
  count after the pad has been seen empty, so the previous step's bottle (still on the pad) or a drifted
  zero is never taken for this step's bottle. Until then the state is "occupied". Found in the 2026-12-21 test
  video: lifting the cleanser off the pad was read as "Niacinamide lifted", and a pad reading ~10 g empty
  "applied" two products the moment a routine started.
"""
from datetime import timedelta

from app import clock

ON_G = 3.0
BAND_G = 0.6
MIN_DOSE_G = 0.05
NEW_BOTTLE_G = 5.0
NEW_BOTTLE_FRACTION = 0.15
MIN_BOTTLE_G = 15.0                    # lighter than any bottle on the shelf; drift of a badly zeroed pad is below it
LOOKBACK = timedelta(seconds=30)       # a bottle put down just before the step started still counts
STALE_S = 15                           # no sample for this long: the scale isn't reporting
# stored with each step's measured grams, so a dose can be traced to the rule that produced it
METHOD = {'name': 'weigh-station', 'on_g': ON_G, 'band_g': BAND_G, 'min_dose_g': MIN_DOSE_G,
          'new_bottle_g': NEW_BOTTLE_G, 'new_bottle_fraction': NEW_BOTTLE_FRACTION, 'min_bottle_g': MIN_BOTTLE_G,
          'clear_first': True}


def samples(conn, since_iso: str) -> list[tuple[str, float | None]]:
    return [(r['sampled_at'], r['grams']) for r in conn.execute(
        'SELECT sampled_at, grams FROM weights WHERE sampled_at >= ? ORDER BY sampled_at, seq', (since_iso,))]


def analyse(series: list[tuple[str, float | None]], now=None, clear_first: bool = False) -> dict:
    """series: (iso time, grams) oldest first. clear_first: ignore everything before the pad is first empty."""
    now = now or clock.utcnow()
    if not series:
        return {'state': 'no_data'}
    last_t, last_g = series[-1]
    age = (now - clock.parse(last_t)).total_seconds()
    if age > STALE_S:
        return {'state': 'no_data', 'age_s': round(age)}
    if last_g is None:
        return {'state': 'uncalibrated'}
    if clear_first:
        first_empty = next((i for i, (_, g) in enumerate(series) if g is not None and g < ON_G), None)
        if first_empty is None:
            return {'state': 'occupied', 'current_g': round(last_g, 2)}
        series = series[first_empty:]
    bottles = []          # per bottle: list of runs; per run: list of stable readings
    run, window = None, []
    for _, g in series:
        if g is None or g < ON_G:
            run, window = None, []
            continue
        window = (window + [g])[-3:]
        if len(window) < 3 or max(window) - min(window) > BAND_G:
            continue
        value = sorted(window)[1]
        if value < MIN_BOTTLE_G:
            continue
        if run is None:
            previous = bottles[-1][-1][-1] if bottles else None
            if previous is None or abs(value - previous) > max(NEW_BOTTLE_G, NEW_BOTTLE_FRACTION * previous):
                bottles.append([])
            run = []
            bottles[-1].append(run)
        if not run or abs(run[-1] - value) > 0.02:
            run.append(round(value, 2))
    on_pad = last_g >= ON_G
    if not bottles:
        light = on_pad and len(window) == 3 and max(window) < MIN_BOTTLE_G
        return {'state': 'occupied' if light else 'on_pad' if on_pad else 'empty', 'current_g': round(last_g, 2)}
    runs = bottles[-1]
    start_g, latest = runs[0][0], runs[-1][-1]
    dispensed = max(0.0, round(start_g - latest, 2))
    moved = len(runs) > 1 or len(runs[0]) > 1                 # lifted and put back, or pumped on the pad
    settled = on_pad and len(window) == 3 and max(window) - min(window) <= BAND_G
    return {'state': 'on_pad' if on_pad else 'lifted', 'current_g': round(last_g, 2), 'start_g': start_g,
            'last_g': latest, 'dispensed_g': dispensed,
            'returned': bool(settled and moved and dispensed >= MIN_DOSE_G)}


def live(conn, step_started_at: str, now=None, first: bool = True, tagged: bool = False) -> dict:
    """This step's reading. first: the routine's first step (a bottle put down just before Start counts).
    tagged: this step's own tag has been read, so the bottle on the pad is known to be the right one and the
    pad needn't have been seen empty first."""
    start = clock.parse(step_started_at)
    return analyse(samples(conn, clock.iso(start - LOOKBACK if first else start)), now, clear_first=not tagged)
