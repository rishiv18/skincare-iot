"""The Apply camera stage of a routine step: coverage stored per step (linked to session, step and bottle), with
mg/cm² from the step's measured grams and the method that produced every derived value."""
import itertools
import json

import pytest
from fastapi.testclient import TestClient

from app import clock as app_clock
from app import coverage_data
from tests.conftest import KEY, Clock, query

ids = itertools.count()
seq = itertools.count()


def eid():
    return f'cov-{next(ids)}'


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


@pytest.fixture
def cam(env, monkeypatch):
    monkeypatch.setenv('SKINCARE_COVERAGE_STEP', '1')
    from app.main import create_app
    with TestClient(create_app(), headers={'X-API-Key': KEY}) as c:
        yield c


def shelf(client):
    made = {}
    for name, cat, dose in [('Hydrating Cleanser', 'Cleanser', None), ('Niacinamide 10% + Zinc 1%', 'Serum', 0.3)]:
        p = client.post('/api/products', json={'name': name, 'category': cat, 'dose_g': dose}).json()
        made[cat] = client.post('/api/bottles', json={'product_id': p['id']}).json()['bottle_id']
    return made


def weigh(client, clock, *grams):
    samples = []
    for g in grams:
        clock.advance(seconds=1)
        samples.append({'sample_id': f'w{next(seq)}', 'seq': next(seq), 'sampled_at': app_clock.iso(clock.now),
                        'raw': int(g * 1000), 'grams': g, 'time_quality': 'synced'})
    return client.post('/api/weights/batch', json={'device_id': 'dock-1', 'samples': samples})


def current(client):
    return client.get('/api/sessions/current').json()['session']


def touches_on(zones, frames=10):
    fmap = coverage_data.face_map()
    names = fmap['zones'] + fmap['avoid']
    return [frames if names[s[5]] in zones else 0 for s in fmap['samples']]


def send(client, s, **body):
    return client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/coverage",
                       json={'event_id': eid(), **body})


def test_product_types():
    t = coverage_data.product_type
    assert t({'name': 'Gel Cleanser', 'category': 'Cleanser'}) == 'cleanser'
    assert t({'name': 'Glow Toner', 'category': 'Toner'}) == 'toner'
    assert t({'name': 'Daily SPF50', 'category': 'Sunscreen'}) == 'sunscreen'
    assert t({'name': 'Caffeine Eye Cream', 'category': 'Moisturiser'}) == 'eye_cream'
    assert t({'name': 'Blemish Spot Gel', 'category': 'Other'}) is None
    assert set(coverage_data.TARGETS) >= {'serum', 'moisturiser', 'sunscreen', 'eye_cream', 'cleanser', 'toner'}


def test_returned_bottle_waits_for_the_camera_then_stores_coverage_for_the_step(cam, clock):
    shelf(cam)
    s = cam.post('/api/sessions', json={'routine': 'AM', 'event_id': eid()}).json()['session']
    assert s['current']['coverage'] == {'needed': True, 'done': False, 'product_type': 'cleanser'}
    weigh(cam, clock, 0.0, 150.2, 150.2, 150.2)
    weigh(cam, clock, 0.1, 0.0, 0.0)
    weigh(cam, clock, 149.1, 149.1, 149.1)       # back on the pad: applied, but the step waits for the camera
    s = current(cam)
    assert s['index'] == 0 and s['current']['applied_at'] and s['current']['used_g'] == 1.1
    assert s['current']['wait_until'] is None and not s['current']['coverage']['done']

    touches = touches_on({'left_cheek', 'right_cheek', 'forehead'})
    method = {'name': 'hand-coverage', 'version': 'coverage-test', 'min_frames': 3, 'radius': 0.05}
    r = send(cam, s, tracked=True, started_at=app_clock.iso(clock.now), touches=touches,
             report={'coverage_pct': 70, 'missed': ['chin', 'nose']}, method=method)
    assert r.status_code == 200
    s = r.json()['session']
    assert s['index'] == 1                        # cleanser has no wait: step completed
    assert s['steps'][0]['status'] == 'completed'

    row = query(cam.app.state.settings.db_path, 'SELECT * FROM step_coverage')[0]
    assert row['session_id'] == s['session_id'] and row['step_id'] == s['steps'][0]['step_id']
    assert row['product_type'] == 'cleanser' and row['tracked'] == 1 and row['grams'] == 1.1
    assert json.loads(row['touches']) == touches
    assert json.loads(row['report'])['missed'] == ['chin', 'nose']
    m = json.loads(row['method'])
    assert m['version'] == 'coverage-test' and m['dose'] == coverage_data.DOSE_VERSION
    d = json.loads(row['dose'])
    assert d['method'] == coverage_data.DOSE_VERSION and 'per_point' not in d
    assert d['mg_per_cm2_zone']['chin'] == 0 and d['mg_per_cm2_zone']['left_cheek'] > 0
    assert d['mg_per_cm2_covered'] > d['mg_per_cm2_target'] > 0


def test_camera_then_absorb_wait_and_untracked_fallback(cam, clock):
    shelf(cam)
    s = cam.post('/api/sessions', json={'routine': 'AM', 'event_id': eid()}).json()['session']
    s = cam.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/skip",
                 json={'event_id': eid(), 'revision': s['revision']}).json()['session']
    r = cam.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/apply", json={'event_id': eid()})
    s = r.json()['session']
    assert s['index'] == 1 and s['current']['wait_until'] is None      # serum: camera first, no timer yet
    assert send(cam, s, tracked=True, touches=[1, 2]).status_code == 422          # wrong face map size
    e = eid()
    body = {'event_id': e, 'tracked': False}                            # camera denied: no touches stored
    url = f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/coverage"
    s = cam.post(url, json=body).json()['session']
    assert s['current']['wait_until'] and s['current']['coverage']['done']   # absorb wait has started
    assert cam.post(url, json=body).json()['session']['revision'] == s['revision']   # replay is idempotent
    row = query(cam.app.state.settings.db_path, 'SELECT * FROM step_coverage')[0]
    assert row['tracked'] == 0 and row['touches'] is None and row['dose'] is None
    assert json.loads(row['method'])['dose'] == coverage_data.DOSE_VERSION


def test_coverage_before_apply_is_a_conflict(cam, clock):
    shelf(cam)
    s = cam.post('/api/sessions', json={'routine': 'AM', 'event_id': eid()}).json()['session']
    assert send(cam, s, tracked=False).status_code == 409


def test_derived_values_carry_their_method(cam, clock):
    shelf(cam)
    s = cam.post('/api/sessions', json={'routine': 'AM', 'event_id': eid()}).json()['session']
    s = cam.post(f"/api/sessions/{s['session_id']}/abandon", json={'event_id': eid()}).json()['session']
    a = s['adherence']
    assert a['method'] == 'adherence-v1' and a['weigh_station_method']['band_g'] > 0


def test_tracker_files_are_served_and_nothing_else(cam):
    for path in ('coverage.js', 'face_map.js'):
        assert cam.get(f'/coverage-lib/{path}').status_code == 200
    for path in ('serve.py', 'app.js', '../app/config.py', 'vendor/../serve.py', 'index.html'):
        assert cam.get(f'/coverage-lib/{path}').status_code == 404


def test_steps_say_which_are_rinse_off(cam, clock):
    shelf(cam)
    s = cam.post('/api/sessions', json={'routine': 'AM', 'event_id': eid()}).json()['session']
    assert [st['rinse_off'] for st in s['steps']] == [True, False]


def test_phone_errors_are_logged(cam):
    from pathlib import Path
    r = cam.post('/api/client-log', json={'message': 'guide: camera refused: NotAllowedError', 'page': 'routine'})
    assert r.status_code == 200
    log = Path(cam.app.state.settings.db_path).parent / 'client.log'
    assert 'camera refused' in log.read_text(encoding='utf-8')
    assert cam.post('/api/client-log', json={'message': 'x'}, headers={'X-API-Key': 'wrong'}).status_code == 401
