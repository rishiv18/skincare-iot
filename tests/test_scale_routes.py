import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'firmware'))

from sampleq import make_weight, to_payload  # noqa: E402
from tests.conftest import make_plan, query  # noqa: E402


def test_weight_batch_is_saved_and_deduplicated(client, env):
    s1 = to_payload(make_weight('esp', 'b', 0, -119150, 0.4, 0, epoch_s=1_794_787_200))
    s2 = to_payload(make_weight('esp', 'b', 1, -180000, None, 0))      # uncalibrated: grams null
    r = client.post('/api/weights/batch', json={'device_id': 'esp', 'samples': [s1, s2]})
    assert r.status_code == 200, r.text
    assert {k: v for k, v in (r.json()).items() if k != 'power'} == {'saved': 2, 'duplicates': 0, 'command': None}
    assert client.post('/api/weights/batch', json={'device_id': 'esp', 'samples': [s1]}).json()['duplicates'] == 1
    rows = query(env, 'SELECT sample_id, raw, grams, time_quality FROM weights ORDER BY seq')
    assert [tuple(r) for r in rows] == [('esp-b-w0', -119150, 0.4, 'synced'), ('esp-b-w1', -180000, None, 'uncertain')]
    latest = client.get('/api/weights/latest').json()
    assert latest['weight']['raw'] == -180000


def test_latest_weight_when_none(client):
    assert client.get('/api/weights/latest').json() == {'weight': None}


def usage(event_id, lifted, returned, used=2.0):
    return {'event_id': event_id, 'device_id': 'esp', 'lifted_at': lifted, 'returned_at': returned,
            'off_s': 30, 'before_g': 150.0, 'after_g': 150.0 - used, 'used_g': used}


def test_usage_event_is_idempotent(client):
    body = usage('esp-b-u1', '2026-11-16T07:00:00+00:00', '2026-11-16T07:00:30+00:00')
    assert {k: v for k, v in (client.post('/api/usage', json=body).json()).items() if k != 'power'} == {'saved': True, 'duplicate': False}
    assert {k: v for k, v in (client.post('/api/usage', json=body).json()).items() if k != 'power'} == {'saved': False, 'duplicate': True}
    [u] = client.get('/api/usage').json()
    assert u['used_g'] == 2.0 and u['product'] is None


def test_usage_is_attributed_to_the_bottle_tapped_during_the_lift(client):
    made = make_plan(client, n=2)
    tap = {'uid': made[1]['uid'], 'device_id': 'esp', 'event_id': 'esp-b-t1',
           'event_time': '2026-11-16T07:00:10+00:00'}
    assert client.post('/api/scans', json=tap).status_code == 200
    client.post('/api/usage', json=usage('u-match', '2026-11-16T07:00:05+00:00', '2026-11-16T07:00:40+00:00'))
    client.post('/api/usage', json=usage('u-later', '2026-11-16T09:00:00+00:00', '2026-11-16T09:00:30+00:00'))
    by_id = {u['event_id']: u for u in client.get('/api/usage').json()}
    assert by_id['u-match']['product']['name'] == made[1]['name']
    assert by_id['u-later']['product'] is None


def weights_reply(client, seq):
    s = to_payload(make_weight('esp', 'b', seq, -180000, None, 0))
    return client.post('/api/weights/batch', json={'device_id': 'esp', 'samples': [s]}).json()


def test_zero_request_reaches_the_dock_and_its_report_closes_it(client):
    req = client.post('/api/scale/zero').json()
    cmd = weights_reply(client, 1)['command']
    assert cmd == {'id': req['id'], 'kind': 'zero', 'grams': None}
    assert weights_reply(client, 2)['command']['id'] == req['id']          # repeated until reported
    r = client.post('/api/scale/report', json={'command_id': req['id'], 'kind': 'zero', 'ok': True,
                                               'message': 'Zeroed', 'offset': -180000})
    assert r.status_code == 200
    assert weights_reply(client, 3)['command'] is None
    done = client.get(f"/api/scale/requests/{req['id']}").json()
    assert done['ok'] == 1 and done['raw_offset'] == -180000 and done['sent_at'] and done['done_at']


def test_calibrate_request_carries_the_mass_and_a_new_request_replaces_the_old(client):
    first = client.post('/api/scale/calibrate', json={'grams': 206}).json()
    second = client.post('/api/scale/calibrate', json={'grams': 206}).json()
    assert weights_reply(client, 1)['command'] == {'id': second['id'], 'kind': 'span', 'grams': 206.0}
    assert client.get(f"/api/scale/requests/{first['id']}").json()['message'] == 'Replaced by a newer request'
    assert client.post('/api/scale/calibrate', json={'grams': 0}).status_code == 422


def test_an_old_request_is_not_sent(client, env, monkeypatch):
    from datetime import timedelta
    from app import clock
    req = client.post('/api/scale/zero').json()
    later = clock.utcnow() + timedelta(minutes=3)
    monkeypatch.setattr(clock, 'utcnow', lambda: later)
    assert weights_reply(client, 1)['command'] is None
    assert client.get(f"/api/scale/requests/{req['id']}").json()['ok'] == 0


def test_auto_zero_reports_are_logged(client):
    r = client.post('/api/scale/report', json={'kind': 'auto_zero', 'ok': True, 'shift_g': 1.2, 'offset': 5})
    assert r.status_code == 200
    [row] = client.get('/api/scale/log').json()
    assert row['kind'] == 'auto_zero' and row['shift_g'] == 1.2
