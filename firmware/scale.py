# Load-cell logic with no hardware imports, so it is tested on the host.
# The HX711 driver is hx711.py; calibration values live in scale_cal.json on the board.
import json


def median(values):
    s = sorted(values)
    return s[len(s) // 2]


class Calibration:
    """grams = (raw - offset) / counts_per_g. counts_per_g may be negative (load cell mounted upside down)."""

    def __init__(self, offset=0, counts_per_g=None):
        self.offset = offset
        self.counts_per_g = counts_per_g

    def grams(self, raw):
        if not self.counts_per_g:
            return None
        return (raw - self.offset) / self.counts_per_g


def load_cal(path):
    try:
        with open(path) as f:
            d = json.load(f)
        return Calibration(d.get('offset', 0), d.get('counts_per_g'))
    except (OSError, ValueError):
        return Calibration()


def save_cal(path, cal):
    with open(path, 'w') as f:
        json.dump({'offset': cal.offset, 'counts_per_g': cal.counts_per_g}, f)


class UsageDetector:
    """Finds 'bottle lifted, then put back' in a 1 Hz weight series and reports the grams used.

    - Stable: the last `stable_n` samples lie within `band_g`. The stable value is their median.
    - Lift: a sample falls more than `lift_g` below the last stable weight (the baseline).
    - Return: while lifted, the weight is stable again and more than `lift_g` above the lowest
      weight seen while lifted. used = baseline before the lift - stable weight after the return.
    - Lifts shorter than `min_off_s` are knocks, not uses: no event, baseline moves on.
    - Lifts longer than `max_off_s` are a bottle put away and brought back later (or another bottle), not a dose:
      no event, baseline moves on. (A 2-hour lift was logged as a 2.5 g "use" on 2026-12-20.)
    """

    def __init__(self, lift_g=15.0, band_g=1.5, stable_n=3, min_off_s=3, max_off_s=300):
        self.lift_g = lift_g
        self.band_g = band_g
        self.stable_n = stable_n
        self.min_off_s = min_off_s
        self.max_off_s = max_off_s
        self.window = []          # (grams, t, stamp)
        self.baseline = None
        self.lifted = None        # {'t', 'stamp', 'before', 'low'}

    def feed(self, grams, t, stamp=None):
        """Add one sample (t in seconds). Returns a usage event dict or None."""
        self.window.append((grams, t, stamp))
        if len(self.window) > self.stable_n:
            self.window.pop(0)
        values = [w[0] for w in self.window]
        stable = len(values) == self.stable_n and max(values) - min(values) <= self.band_g
        value = median(values) if stable else None

        if self.lifted is None:
            if self.baseline is not None and grams < self.baseline - self.lift_g:
                self.lifted = {'t': t, 'stamp': stamp, 'before': self.baseline, 'low': grams}
            elif stable:
                self.baseline = value
            return None

        lifted = self.lifted
        lifted['low'] = min(lifted['low'], grams)
        if not (stable and value > lifted['low'] + self.lift_g):
            return None
        # Back on the scale and settled. The return happened at the start of the stable window.
        _, t_back, stamp_back = self.window[0]
        self.lifted = None
        self.baseline = value
        off_s = t_back - lifted['t']
        if off_s < self.min_off_s or off_s > self.max_off_s:
            return None
        return {
            'before_g': lifted['before'],
            'after_g': value,
            'used_g': lifted['before'] - value,
            'off_s': off_s,
            'lifted_stamp': lifted['stamp'],
            'returned_stamp': stamp_back,
        }


class AutoZero:
    """Automatic zero tracking, as on kitchen scales.

    When the empty pad reads within `capture_g` of zero and stays within `band_g` for `hold_s` one-second
    samples, the zero (offset) moves to the current reading. Slow drift (temperature, creep, being carried
    around) is removed without anyone pressing a button. It never runs while a bottle is lifted: a dose is
    before - after, so moving the zero mid-lift would add the shift to the dose. With a bottle on the pad
    the reading is far from zero, so it doesn't run then either.
    """

    def __init__(self, capture_g=3.0, band_g=1.0, hold_s=10, min_shift_g=0.3):
        self.capture_g = capture_g
        self.band_g = band_g
        self.hold_s = hold_s
        self.min_shift_g = min_shift_g
        self.window = []          # (raw, grams)

    def feed(self, raw, grams, lifted):
        """One sample. Returns (new_offset, shift_g) when the zero should move, else None."""
        if grams is None or lifted or abs(grams) > self.capture_g:
            self.window = []
            return None
        self.window.append((raw, grams))
        if len(self.window) < self.hold_s:
            return None
        g = [w[1] for w in self.window]
        raws = [w[0] for w in self.window]
        self.window = []
        if max(g) - min(g) > self.band_g:
            return None
        shift = median(g)
        if abs(shift) < self.min_shift_g:
            return None
        return median(raws), shift


class CalibrationJob:
    """A 'zero' or 'span' request from the phone app, done on the next steady readings.

    zero: the empty pad's reading becomes the offset (the "zero" button).
    span: with a known mass on the pad, counts_per_g = (reading - offset) / grams (done once per load cell).
    feed() takes one raw sample a second and returns a result dict when finished (ok or not).
    """

    def __init__(self, cmd_id, kind, grams=None, samples=5, timeout_s=20):
        self.cmd_id = cmd_id
        self.kind = kind
        self.grams = grams
        self.samples = samples
        self.timeout_s = timeout_s
        self.raws = []
        self.seen = 0

    def _band(self, cal):
        # steady = the last few readings within 1 g; before calibration, within a generous raw range
        return abs(cal.counts_per_g) * 1.0 if cal.counts_per_g else 2000

    def feed(self, raw, cal):
        self.seen += 1
        self.raws.append(raw)
        self.raws = self.raws[-self.samples:]
        result = {'command_id': self.cmd_id, 'kind': self.kind}
        if self.kind not in ('zero', 'span'):
            return dict(result, ok=False, message='Unknown request')
        if self.kind == 'span' and not cal.counts_per_g and cal.offset == 0:
            return dict(result, ok=False, message='Zero the empty scale first')
        if self.kind == 'span' and not (self.grams and self.grams > 0):
            return dict(result, ok=False, message='No mass given')
        steady = len(self.raws) == self.samples and max(self.raws) - min(self.raws) <= self._band(cal)
        if not steady:
            if self.seen >= self.timeout_s:
                return dict(result, ok=False, message='The reading kept moving. Keep the dock still and try again')
            return None
        value = median(self.raws)
        if self.kind == 'zero':
            cal.offset = value
            return dict(result, ok=True, message='Zeroed', offset=cal.offset, counts_per_g=cal.counts_per_g)
        change = value - cal.offset
        if abs(change) < 50:
            return dict(result, ok=False, message='Hardly any change. Is the mass on the pad?')
        cal.counts_per_g = change / self.grams
        return dict(result, ok=True, message='Calibrated with %g g' % self.grams, offset=cal.offset,
                    counts_per_g=cal.counts_per_g)
