import itertools

import pytest

from tests.conftest import Clock, make_plan

ids = itertools.count()


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def cue(client, device='dock-1'):
    r = client.get('/api/dock/cue', params={'device_id': device})
    assert r.status_code == 200
    return r.json()


def start(client):
    return client.post('/api/sessions', json={'routine': 'AM', 'event_id': f'd-{next(ids)}'}).json()['session']


def complete(client, s):
    return client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/complete",
                       json={'event_id': f'd-{next(ids)}', 'revision': s['revision']}).json()['session']


def tap(client, uid):
    return client.post('/api/scans', json={'uid': uid, 'device_id': 'dock-1', 'event_id': f'd-{next(ids)}'}).json()


def test_idle_cue(client, clock):
    c = cue(client)
    assert c['state'] == 'idle' and c['led_position'] is None and c['revision'] == 0
    assert c['session_id'] is None and c['step_id'] is None and c['expires_in_s'] == 5
    assert 'server_time' in c


def test_device_id_required(client, clock):
    assert client.get('/api/dock/cue').status_code == 422


def test_guide_cue_points_at_first_bottle(client, clock):
    make_plan(client)
    s = start(client)
    c = cue(client)
    assert c['state'] == 'guide' and c['led_position'] == 0
    assert c['session_id'] == s['session_id'] and c['step_id'] == s['current']['step_id']
    assert c['revision'] == s['revision']


def test_selected_cue_after_matching_tap(client, clock):
    made = make_plan(client)
    start(client)
    tap(client, made[0]['uid'])
    c = cue(client)
    assert c['state'] == 'selected' and c['led_position'] == 0


def test_cue_follows_complete(client, clock):
    make_plan(client)
    s = start(client)
    before = cue(client)
    complete(client, s)
    after = cue(client)
    assert after['led_position'] == 1 and after['revision'] > before['revision']


def test_wrong_tap_cue_then_reverts(client, clock):
    made = make_plan(client)
    start(client)
    tap(client, made[2]['uid'])
    assert cue(client)['state'] == 'wrong'
    clock.advance(seconds=4)
    assert cue(client)['state'] == 'guide'


def test_done_cue_after_last_step(client, clock):
    make_plan(client, n=1)
    s = start(client)
    complete(client, s)
    c = cue(client)
    assert c['state'] == 'done' and c['led_position'] is None
    clock.advance(seconds=6)
    assert cue(client)['state'] == 'idle'


def test_dock_online_flag(client, clock):
    def online():
        return client.get('/api/sessions/current').json()['dock_online']
    assert online() is False
    cue(client)
    assert online() is True
    clock.advance(seconds=16)
    assert online() is False


def test_cue_key_changes_whenever_the_light_changes(client, clock):
    made = make_plan(client, n=2)
    s = start(client)
    guide = cue(client)['cue_key']
    tap(client, made[1]['uid'])
    wrong = cue(client)['cue_key']
    clock.advance(seconds=4)
    back = cue(client)['cue_key']
    assert len({guide, wrong, back}) == 3
    client.patch(f"/api/bottles/{made[0]['bottle_id']}", json={'led_position': 4})
    moved = cue(client)
    assert moved['led_position'] == 4 and moved['cue_key'] != back


def test_cue_key_differs_between_idle_after_sessions(client, clock):
    make_plan(client, n=1)
    idle_before = cue(client)['cue_key']
    s = start(client)
    complete(client, s)
    done = cue(client)['cue_key']
    clock.advance(seconds=6)
    idle_after = cue(client)['cue_key']
    assert done != idle_after and done != idle_before
