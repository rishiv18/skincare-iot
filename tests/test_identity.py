"""Which bottle is on the pad (2026-12-21 test video): a drifted empty pad, the previous step's bottle still on
the pad, and NFC tags. A dose only counts by itself for the right bottle; the phone can always apply by hand."""
import itertools

import pytest

from app import clock as app_clock, station
from tests.conftest import Clock, make_plan
from tests.test_station import at_end, series

ids, seq = itertools.count(), itertools.count()


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def eid():
    return f'id-{next(ids)}'


def weigh(client, clock, *grams):
    samples = []
    for g in grams:
        clock.advance(seconds=1)
        samples.append({'sample_id': f'w{next(seq)}', 'seq': next(seq), 'sampled_at': app_clock.iso(clock.now),
                        'raw': int(g * 1000), 'grams': g, 'time_quality': 'synced'})
    assert client.post('/api/weights/batch', json={'device_id': 'dock-1', 'samples': samples}).status_code == 200


def tap(client, uid):
    return client.post('/api/scans', json={'uid': uid, 'device_id': 'dock-1', 'event_id': eid()}).json()


def current(client):
    return client.get('/api/sessions/current').json()['session']


def start(client):
    return client.post('/api/sessions', json={'routine': 'AM', 'event_id': eid()}).json()['session']


def test_light_drift_is_not_a_bottle():
    s = series(10.2, 12.9, 9.7, 9.7, 9.8, 14.6, 10.5, 7.2, 10.4, 10.4, 10.4)
    r = station.analyse(s, at_end(s))
    assert r['state'] == 'occupied' and 'returned' not in r


def test_clear_first_waits_for_an_empty_pad():
    s = series(61.9, 61.9, 61.9, 61.9)
    assert station.analyse(s, at_end(s), clear_first=True)['state'] == 'occupied'
    s = series(61.9, 61.9, 0.0, 0.1, 30.2, 30.2, 30.2)
    r = station.analyse(s, at_end(s), clear_first=True)
    assert r['state'] == 'on_pad' and r['start_g'] == 30.2


def test_drifted_pad_never_applies_at_start(client, clock):
    make_plan(client)
    start(client)
    weigh(client, clock, 10.2, 12.9, 9.7, 9.7, 9.8, 14.6, 10.5, 7.2, 10.4, 10.4, 10.4)
    s = current(client)
    assert s['index'] == 0 and s['current']['applied_at'] is None
    assert s['current']['live']['state'] == 'occupied'


def test_tagged_bottle_waits_for_its_tag_then_applies(client, clock):
    made = make_plan(client)
    start(client)
    weigh(client, clock, 0.0, 52.3, 52.3, 52.3, 0.0, 0.0, 51.9, 51.9, 51.9)
    s = current(client)
    assert s['index'] == 0 and s['current']['live']['returned']          # dosed, but not known to be the right bottle
    assert s['current']['tag'] == {'paired': True, 'result': None, 'matched_at': None, 'bottle': None}
    assert tap(client, made[0]['uid'])['result'] == 'match'
    s = current(client)
    assert s['index'] == 1 and s['steps'][0]['used_g'] == 0.4


def test_wrong_tag_says_which_bottle_and_does_not_apply(client, clock):
    made = make_plan(client)
    start(client)
    tap(client, made[1]['uid'])
    weigh(client, clock, 0.0, 52.3, 52.3, 52.3, 0.0, 0.0, 51.9, 51.9, 51.9)
    s = current(client)
    assert s['index'] == 0
    assert s['current']['tag']['result'] == 'wrong' and s['current']['tag']['bottle']['name'] == 'Product 1'


def test_use_it_anyway_applies_by_hand_with_the_measured_dose(client, clock):
    make_plan(client)
    s = start(client)
    weigh(client, clock, 0.0, 52.3, 52.3, 52.3, 0.0, 0.0, 51.9, 51.9, 51.9)
    r = client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/apply", json={'event_id': eid()})
    assert r.json()['session']['steps'][0]['used_g'] == 0.4


def test_previous_bottle_left_on_the_pad_is_not_the_next_one(client, clock):
    made = make_plan(client)
    start(client)
    tap(client, made[0]['uid'])
    weigh(client, clock, 0.0, 61.9, 61.9, 61.9, 0.0, 0.0, 61.3, 61.3, 61.3)
    s = current(client)
    assert s['index'] == 1                                                 # step 0 done, its bottle still on the pad
    weigh(client, clock, 61.3, 61.3, 61.3)
    assert current(client)['current']['live']['state'] == 'occupied'
    weigh(client, clock, 0.0, 0.0)                                         # taken off: not "the serum lifted"
    assert current(client)['current']['live']['state'] == 'empty'
    weigh(client, clock, 30.2, 30.2, 30.2)
    live = current(client)['current']['live']
    assert live['state'] == 'on_pad' and live['start_g'] == 30.2
