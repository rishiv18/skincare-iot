"""Host tests for the load-cell logic (firmware/scale.py)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'firmware'))

from scale import Calibration, UsageDetector, load_cal, median, save_cal  # noqa: E402


def test_median_of_odd_and_even_lists():
    assert median([5, 1, 3]) == 3
    assert median([4, 1, 3, 2]) == 3      # upper middle; fine for filtering


def test_calibration_converts_counts_to_grams_and_handles_negative_factor():
    assert Calibration(offset=1000, counts_per_g=-50).grams(-4000) == pytest.approx(100.0)
    assert Calibration(offset=1000).grams(5000) is None    # not calibrated yet


def test_calibration_round_trips_through_a_file(tmp_path):
    path = str(tmp_path / 'cal.json')
    assert load_cal(path).counts_per_g is None              # missing file -> uncalibrated
    save_cal(path, Calibration(offset=-119150, counts_per_g=-421.5))
    cal = load_cal(path)
    assert (cal.offset, cal.counts_per_g) == (-119150, -421.5)


def feed(det, values, start=0):
    events = []
    for i, g in enumerate(values):
        ev = det.feed(g, start + i, stamp=start + i)
        if ev:
            events.append(ev)
    return events


def test_lift_and_return_reports_grams_used():
    det = UsageDetector()
    trace = [150.0] * 5 + [0.2] * 10 + [147.6] * 5     # bottle off for 10 s, 2.4 g lighter
    [ev] = feed(det, trace)
    assert ev['before_g'] == pytest.approx(150.0)
    assert ev['after_g'] == pytest.approx(147.6)
    assert ev['used_g'] == pytest.approx(2.4)
    assert ev['lifted_stamp'] == 5
    assert ev['returned_stamp'] == 15
    assert ev['off_s'] == 10


def test_noise_and_slow_drift_do_not_trigger_events():
    det = UsageDetector()
    trace = [150 + 0.4 * ((-1) ** i) + i * 0.01 for i in range(300)]
    assert feed(det, trace) == []


def test_brief_bump_is_ignored():
    det = UsageDetector()
    trace = [150.0] * 5 + [100.0] + [150.0] * 5         # one-second dip from knocking it
    assert feed(det, trace) == []


def test_bottle_put_away_for_hours_is_not_a_use():
    det = UsageDetector(max_off_s=300)
    trace = [76.0] * 5 + [-3.0] * 400 + [73.5] * 5     # off for ~7 minutes, comes back 2.5 g lighter
    assert feed(det, trace) == []
    # the baseline moved on: the next real dose is measured from the returned weight
    [ev] = feed(det, [73.5] * 3 + [-3.0] * 10 + [73.2] * 5)
    assert ev['used_g'] == pytest.approx(0.3)


def test_waits_for_weight_to_settle_after_return():
    det = UsageDetector()
    trace = [150.0] * 5 + [0.0] * 6 + [180.0, 120.0, 160.0] + [148.0] * 4
    [ev] = feed(det, trace)
    assert ev['after_g'] == pytest.approx(148.0)
    assert ev['used_g'] == pytest.approx(2.0)


def test_placing_a_bottle_on_an_empty_scale_is_not_a_use():
    det = UsageDetector()
    assert feed(det, [0.0] * 5 + [150.0] * 10) == []


def test_two_uses_in_a_row():
    det = UsageDetector()
    trace = [150.0] * 4 + [0.0] * 5 + [148.0] * 4 + [0.0] * 5 + [145.5] * 4
    evs = feed(det, trace)
    assert [round(e['used_g'], 1) for e in evs] == [2.0, 2.5]


# ---- automatic zero tracking and app zero/calibrate requests ----
from scale import AutoZero, CalibrationJob  # noqa: E402


def test_auto_zero_moves_a_drifted_empty_pad_back_to_zero():
    cal = Calibration(offset=1000, counts_per_g=100.0)
    az = AutoZero(hold_s=10)
    moved = None
    for _ in range(10):                       # empty pad now reads 1.5 g: drift
        raw = 1150
        moved = az.feed(raw, cal.grams(raw), lifted=False) or moved
    assert moved == (1150, 1.5)


def test_auto_zero_leaves_bottles_lifts_and_noise_alone():
    cal = Calibration(offset=1000, counts_per_g=100.0)
    az = AutoZero(hold_s=10)
    assert all(az.feed(r, cal.grams(r), lifted=False) is None for r in [1000 + 12000] * 20)   # bottle on: 120 g
    assert all(az.feed(r, cal.grams(r), lifted=True) is None for r in [1150] * 20)            # mid-lift
    noisy = [1000, 1250] * 10                                                                    # 0 / 2.5 g swings
    assert all(az.feed(r, cal.grams(r), lifted=False) is None for r in noisy)
    assert all(az.feed(r, cal.grams(r), lifted=False) is None for r in [1010] * 20)            # 0.1 g: already zero


def test_zero_request_sets_the_offset_on_steady_readings():
    cal = Calibration(offset=0, counts_per_g=None)
    job = CalibrationJob(7, 'zero')
    results = [job.feed(r, cal) for r in [-180010, -179990, -180000, -180005, -179995]]
    assert results[:4] == [None] * 4
    assert results[4]['ok'] and results[4]['command_id'] == 7 and cal.offset == -180000


def test_span_request_with_a_206_g_phone():
    cal = Calibration(offset=-180000, counts_per_g=None)
    job = CalibrationJob(8, 'span', grams=206)
    r = None
    for raw in [-180000 - 206 * 420] * 5:     # this load cell: -420 counts per gram
        r = job.feed(raw, cal) or r
    assert r['ok'] and cal.counts_per_g == -420
    assert round(cal.grams(-180000 - 206 * 420), 1) == 206.0


def test_requests_that_cannot_work_are_refused():
    cal = Calibration(offset=-180000, counts_per_g=None)
    job = CalibrationJob(1, 'span', grams=206)
    r = [job.feed(raw, cal) for raw in [-180010] * 5][-1]                  # nothing on the pad
    assert r['ok'] is False and 'Is the mass on the pad' in r['message'] and cal.counts_per_g is None
    job = CalibrationJob(2, 'zero', timeout_s=8)
    r = [job.feed(raw, cal) for raw in [0, 50000] * 4][-1]                  # never steady
    assert r['ok'] is False and 'kept moving' in r['message']
    assert CalibrationJob(3, 'span', grams=206).feed(1, Calibration())['message'] == 'Zero the empty scale first'
