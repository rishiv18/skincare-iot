"""The automatic routine end to end through the API: chosen products, weigh-station dosing, wait timers,
adherence score and the post-routine questionnaire."""
import itertools
from datetime import timedelta

import pytest

from app import clock as app_clock
from tests.conftest import Clock, make_plan

ids = itertools.count()
seq = itertools.count()


def eid():
    return f'flow-{next(ids)}'


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def shelf(client):
    """Cleanser (no wait), serum (60 s absorb wait), moisturiser; all suit the morning."""
    made = {}
    for name, cat, dose in [('Hydrating Cleanser', 'Cleanser', None), ('Niacinamide 10% + Zinc 1%', 'Serum', 0.3),
                            ('Daily Lotion', 'Moisturiser', None)]:
        p = client.post('/api/products', json={'name': name, 'category': cat, 'dose_g': dose}).json()
        made[cat] = client.post('/api/bottles', json={'product_id': p['id']}).json()['bottle_id']
    return made


def start(client):
    return client.post('/api/sessions', json={'routine': 'AM', 'event_id': eid()}).json()['session']


def weigh(client, clock, *grams):
    """The dock sends one sample a second; the clock moves along with it."""
    samples = []
    for g in grams:
        clock.advance(seconds=1)
        samples.append({'sample_id': f'w{next(seq)}', 'seq': next(seq), 'sampled_at': app_clock.iso(clock.now),
                        'raw': int(g * 1000), 'grams': g, 'time_quality': 'synced'})
    return client.post('/api/weights/batch', json={'device_id': 'dock-1', 'samples': samples})


def current(client):
    return client.get('/api/sessions/current').json()


def test_automatic_routine_is_ordered_with_reasons_and_doses(client, clock):
    shelf(client)
    today = client.get('/api/today').json()
    assert today['AM_mode'] == 'auto'
    assert [s['bottle']['name'] for s in today['AM']] == ['Hydrating Cleanser', 'Niacinamide 10% + Zinc 1%', 'Daily Lotion']
    s = start(client)
    assert s['total'] == 3 and s['current']['target_g'] == 1.0                  # typical cleanser dose
    assert s['steps'][1]['target_g'] == 0.3 and s['steps'][1]['timer_seconds'] == 60
    assert 'absorb' in client.get('/api/today').json()['AM'][1]['reason']
    assert s['context']['mode'] == 'auto'


def test_putting_the_bottle_back_on_the_scale_applies_the_product(client, clock):
    shelf(client)
    start(client)
    assert weigh(client, clock, 0.0, 150.2, 150.2, 150.2).status_code == 200    # cleanser placed on the pad
    live = current(client)['session']['current']['live']
    assert live['state'] == 'on_pad' and live['dispensed_g'] == 0
    weigh(client, clock, 0.1, 0.0, 0.0)                                         # lifted, dispensing
    assert current(client)['session']['current']['live']['state'] == 'lifted'
    weigh(client, clock, 149.1, 149.1, 149.1)                                   # back on the pad
    s = current(client)['session']
    assert s['index'] == 1                                                      # no wait: step completed
    assert s['steps'][0]['status'] == 'completed' and s['steps'][0]['used_g'] == 1.1
    assert current(client)['dock_online'] is True


def test_wait_timer_holds_the_step_and_skipping_it_is_recorded(client, clock):
    shelf(client)
    s = start(client)
    s = client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/complete",
                    json={'event_id': eid(), 'revision': s['revision']}).json()['session']
    assert s['current']['bottle']['name'].startswith('Niacinamide')
    r = client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/apply", json={'event_id': eid()})
    s = r.json()['session']
    assert s['index'] == 1 and s['current']['applied_at'] and s['current']['wait_until']    # waiting, not advanced
    clock.advance(seconds=20)
    s = client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/complete",
                    json={'event_id': eid(), 'revision': s['revision']}).json()['session']  # "Skip wait"
    assert s['steps'][1]['wait_skipped'] is True
    s = client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/skip",
                    json={'event_id': eid(), 'revision': s['revision']}).json()['session']
    assert s['outcome'] == 'partial'                                            # moisturiser is required
    a = s['adherence']
    assert a['parts']['completion'] == 0.5 and a['parts']['waits'] == 0 and 0 < a['score'] < 100


def test_waiting_out_the_timer_is_not_a_skip(client, clock):
    shelf(client)
    s = start(client)
    for _ in range(3):
        step = s['current']['step_id']
        s = client.post(f"/api/sessions/{s['session_id']}/steps/{step}/apply", json={'event_id': eid()}).json()['session']
        if s['outcome'] == 'in_progress' and s['current']['step_id'] == step:
            clock.advance(seconds=61)
            s = client.post(f"/api/sessions/{s['session_id']}/steps/{step}/complete",
                            json={'event_id': eid(), 'revision': s['revision']}).json()['session']
    assert s['outcome'] == 'complete' and s['adherence']['score'] == 100


def test_questionnaire_is_saved_with_the_routine(client, clock):
    shelf(client)
    s = start(client)
    s = client.post(f"/api/sessions/{s['session_id']}/abandon", json={'event_id': eid()}).json()['session']
    r = client.post(f"/api/sessions/{s['session_id']}/feedback", json={'skin_feel': 4, 'confidence': 5, 'note': 'ok'})
    assert r.json()['session']['feedback'] == {'skin_feel': 4, 'confidence': 5, 'note': 'ok'}
    assert client.post(f"/api/sessions/{s['session_id']}/feedback", json={'skin_feel': 9}).status_code == 422


def test_saving_a_plan_switches_to_manual_and_back(client, clock):
    made = make_plan(client, n=2)
    assert client.get('/api/routines/AM').json()['mode'] == 'manual'
    assert [s['bottle']['bottle_id'] for s in client.get('/api/today').json()['AM']] == [m['bottle_id'] for m in made]
    client.put('/api/routines/AM/mode', json={'mode': 'auto'})
    today = client.get('/api/today').json()
    assert today['AM_mode'] == 'auto' and today['AM'] == []                     # "Other" products need a time of day
    assert 'Other' in today['AM_left_out'][0]['reason']


def test_product_time_of_day_and_wait_settings_steer_the_routine(client, clock):
    p = client.post('/api/products', json={'name': 'Overnight Mask', 'category': 'Other', 'time_of_day': 'PM',
                                           'leave_on_s': 900}).json()
    client.post('/api/bottles', json={'product_id': p['id']})
    today = client.get('/api/today').json()
    assert today['AM'] == [] and today['PM'][0]['timer_seconds'] == 900
    assert client.patch(f"/api/products/{p['id']}", json={'time_of_day': 'both'}).status_code == 200
    assert len(client.get('/api/today').json()['AM']) == 1


def test_expired_products_are_left_out_and_rinse_off_goes_after_the_cleanser(client, clock):
    made = shelf(client)
    mask = client.post('/api/products', json={'name': 'Clay Mask', 'category': 'Other', 'time_of_day': 'both'}).json()
    client.post('/api/bottles', json={'product_id': mask['id']})
    assert client.patch(f"/api/bottles/{made['Serum']}", json={'expiry_date': '2026-01-01'}).status_code == 200
    today = client.get('/api/today').json()
    names = [s['bottle']['name'] for s in today['AM']]
    assert names == ['Hydrating Cleanser', 'Clay Mask', 'Daily Lotion']
    assert any('use-by' in o['reason'] for o in today['AM_left_out'])
    assert client.patch(f"/api/bottles/{made['Serum']}", json={'expiry_date': '1 Jan'}).status_code == 422


def test_products_carry_care_and_first_use_opens_the_bottle(client, clock):
    shelf(client)
    s = start(client)
    client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/apply", json={'event_id': eid()})
    cleanser = next(p for p in client.get('/api/products').json() if p['category'] == 'Cleanser')
    c = cleanser['bottles'][0]
    assert c['opened_on'] == '2026-11-16'
    assert c['care']['application']['kind'] == 'rinse_off' and c['care']['use_by']['status'] == 'unknown'
    assert c['care']['storage']['max_c'] == 30.0
