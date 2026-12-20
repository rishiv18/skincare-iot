"""Weigh-station analysis of the weight series (app/station.py)."""
from datetime import timedelta

from app import clock, station

T0 = clock.utcnow()


def series(*grams, start=None):
    start = start or T0 - timedelta(seconds=len(grams))
    return [(clock.iso(start + timedelta(seconds=i)), g) for i, g in enumerate(grams)]


def at_end(s):
    return clock.parse(s[-1][0]) + timedelta(seconds=1)


def test_lift_dispense_and_return():
    s = series(0.1, 0.0, 52.31, 52.30, 52.32, 52.3, 0.2, 0.1, 0.0, 51.98, 52.0, 51.99, 52.0)
    r = station.analyse(s, at_end(s))
    assert r['state'] == 'on_pad' and r['start_g'] == 52.31 and r['last_g'] == 51.99
    assert r['dispensed_g'] == 0.32 and r['returned']


def test_while_lifted_the_dose_so_far_is_kept_but_not_returned():
    s = series(52.3, 52.3, 52.3, 0.1, 0.0)
    r = station.analyse(s, at_end(s))
    assert r['state'] == 'lifted' and r['dispensed_g'] == 0 and not r['returned']


def test_pump_on_the_pad_with_hand_pressure_spikes():
    s = series(120.0, 120.1, 120.0, 180.0, 230.5, 119.2, 119.0, 119.1, 119.0)
    r = station.analyse(s, at_end(s))
    assert r['dispensed_g'] == 1.0 and r['returned']


def test_a_different_bottle_starts_a_new_measurement():
    s = series(52.3, 52.3, 52.3, 0.0, 0.0, 31.0, 31.0, 31.1, 0.0, 30.6, 30.6, 30.6)
    r = station.analyse(s, at_end(s))
    assert r['start_g'] == 31.0 and r['dispensed_g'] == 0.4 and r['returned']


def test_just_placed_is_not_returned():
    s = series(0.0, 45.0, 45.0, 45.0)
    r = station.analyse(s, at_end(s))
    assert r['state'] == 'on_pad' and r['dispensed_g'] == 0 and not r['returned']


def test_stale_or_uncalibrated_data():
    s = series(52.0, 52.0)
    assert station.analyse(s, at_end(s) + timedelta(seconds=60))['state'] == 'no_data'
    s = series(None, None)
    assert station.analyse(s, at_end(s))['state'] == 'uncalibrated'
    assert station.analyse([], T0)['state'] == 'no_data'
