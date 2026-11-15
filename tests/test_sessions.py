import itertools

import pytest

from tests.conftest import Clock, make_plan, query

ids = itertools.count()


def eid():
    return f'evt-{next(ids)}'


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def start(client, routine='AM'):
    return client.post('/api/sessions', json={'routine': routine, 'event_id': eid()})


def act(client, s, action, revision=None, event_id=None):
    step = s['current']['step_id']
    return client.post(f"/api/sessions/{s['session_id']}/steps/{step}/{action}",
                       json={'event_id': event_id or eid(), 'revision': s['revision'] if revision is None else revision})


def tap(client, uid, **kw):
    return client.post('/api/scans', json={'uid': uid, 'device_id': 'dock-1', 'event_id': eid(), **kw})


def current(client):
    return client.get('/api/sessions/current').json()['session']


def run(client, actions):
    s = start(client).json()['session']
    for a in actions:
        s = act(client, s, a).json()['session']
    return s


def test_start_returns_first_step(client, clock):
    made = make_plan(client)
    r = start(client)
    assert r.status_code == 201
    s = r.json()['session']
    assert s['revision'] == 1 and s['index'] == 0 and s['total'] == 3
    assert s['outcome'] == 'in_progress' and s['routine'] == 'AM'
    assert s['current']['bottle']['bottle_id'] == made[0]['bottle_id']
    assert s['current']['status'] == 'pending' and s['current']['selected'] is False
    assert [x['status'] for x in s['steps']] == ['pending'] * 3
    assert s['last_tap'] is None


def test_start_twice_returns_same_session(client, clock):
    make_plan(client)
    first = start(client).json()['session']
    again = start(client, 'PM')
    assert again.status_code == 200
    assert again.json()['session']['session_id'] == first['session_id']


def test_start_nothing_due_422(client, clock):
    r = start(client)
    assert r.status_code == 422
    assert r.json()['detail'] == 'Nothing is scheduled for this routine today'


def test_tap_idle_without_session(client, clock):
    make_plan(client)
    r = tap(client, '04:00:00:00').json()
    assert r['result'] == 'idle' and r['bottle']['name'] == 'Product 0' and r['session'] is None


def test_tap_invalid_uid_422(client, clock):
    assert tap(client, 'zz').status_code == 422


def test_tap_match_selects_without_advancing(client, clock):
    made = make_plan(client)
    start(client)
    r = tap(client, made[0]['uid']).json()
    assert r['result'] == 'match'
    s2 = r['session']
    assert s2['index'] == 0 and s2['revision'] == 2
    assert s2['current']['status'] == 'selected' and s2['current']['selected'] is True
    assert s2['last_tap']['result'] == 'match'


def test_tap_wrong_bottle_keeps_step(client, clock):
    made = make_plan(client)
    start(client)
    r = tap(client, made[2]['uid']).json()
    assert r['result'] == 'wrong'
    assert r['session']['current']['status'] == 'pending'
    assert r['session']['last_tap']['bottle']['bottle_id'] == made[2]['bottle_id']


def test_tap_unknown_tag(client, clock):
    make_plan(client)
    start(client)
    r = tap(client, 'AA:BB:CC:DD').json()
    assert r['result'] == 'unknown' and r['bottle'] is None
    assert r['session']['last_tap']['result'] == 'unknown'


def test_complete_without_tap_allowed(client, clock, env):
    make_plan(client)
    s = start(client).json()['session']
    r = act(client, s, 'complete')
    assert r.status_code == 200
    s2 = r.json()['session']
    assert s2['index'] == 1 and s2['revision'] == 2
    assert s2['steps'][0]['status'] == 'completed'
    row = query(env, 'SELECT * FROM session_steps WHERE id=?', (s['current']['step_id'],))[0]
    assert row['selected_at'] is None and row['resolved_at'] is not None


def test_skip_then_complete_gives_partial(client, clock):
    make_plan(client)
    s = run(client, ['complete', 'skip', 'complete'])
    assert s['outcome'] == 'partial' and s['current'] is None
    assert [x['status'] for x in s['steps']] == ['completed', 'skipped', 'completed']


def test_all_complete_gives_complete(client, clock):
    make_plan(client)
    assert run(client, ['complete'] * 3)['outcome'] == 'complete'


def test_skipping_optional_step_still_complete(client, clock):
    make_plan(client, required=False)
    assert run(client, ['skip', 'complete', 'skip'])['outcome'] == 'complete'


def test_session_ended_frees_current(client, clock):
    make_plan(client)
    run(client, ['complete'] * 3)
    assert current(client) is None


def test_duplicate_event_id_replays(client, clock):
    make_plan(client)
    s = start(client).json()['session']
    first = act(client, s, 'complete', event_id='same')
    second = act(client, s, 'complete', event_id='same')
    assert second.status_code == 200 and second.json() == first.json()
    assert current(client)['index'] == 1


def test_stale_revision_409(client, clock):
    make_plan(client)
    s = start(client).json()['session']
    assert act(client, s, 'complete').status_code == 200
    r = act(client, s, 'complete')
    assert r.status_code == 409
    assert r.json()['session']['index'] == 1
    assert current(client)['index'] == 1


def test_action_on_unknown_session_404(client, clock):
    r = client.post('/api/sessions/nope/steps/1/complete', json={'event_id': eid(), 'revision': 1})
    assert r.status_code == 404


def test_action_on_ended_session_409(client, clock):
    make_plan(client, n=1)
    s = start(client).json()['session']
    act(client, s, 'complete')
    assert act(client, s, 'skip', revision=2).status_code == 409


def test_late_tap_other_session_stored_not_applied(client, clock, env):
    made = make_plan(client)
    s = start(client).json()['session']
    r = tap(client, made[0]['uid'], session_id='old-session', step_id=1, revision=1).json()
    assert r['result'] == 'stale'
    assert current(client)['revision'] == s['revision']
    row = query(env, "SELECT * FROM events WHERE type='nfc_late'")[0]
    assert row['accepted'] == 0 and row['reason'] == 'other_session'


def test_late_tap_stale_step(client, clock, env):
    made = make_plan(client)
    s = start(client).json()['session']
    old_step = s['current']['step_id']
    act(client, s, 'complete')
    r = tap(client, made[0]['uid'], session_id=s['session_id'], step_id=old_step).json()
    assert r['result'] == 'stale'
    assert query(env, "SELECT reason FROM events WHERE type='nfc_late'")[0][0] == 'stale_step'


def test_tap_with_current_ids_applies(client, clock):
    made = make_plan(client)
    s = start(client).json()['session']
    r = tap(client, made[0]['uid'], session_id=s['session_id'], step_id=s['current']['step_id']).json()
    assert r['result'] == 'match'


def test_duplicate_tap_event_replays(client, clock):
    made = make_plan(client)
    start(client)
    body = {'uid': made[0]['uid'], 'device_id': 'dock-1', 'event_id': 'tap-1'}
    first = client.post('/api/scans', json=body).json()
    second = client.post('/api/scans', json=body).json()
    assert second['duplicate'] is True and second['result'] == first['result']
    assert current(client)['revision'] == 2


def test_abandon_after_2h(client, clock, env):
    make_plan(client)
    s = start(client).json()['session']
    clock.advance(hours=2, minutes=1)
    assert current(client) is None
    assert query(env, 'SELECT outcome FROM sessions WHERE id=?', (s['session_id'],))[0][0] == 'abandoned'


def test_explicit_abandon(client, clock):
    make_plan(client)
    s = start(client).json()['session']
    r = client.post(f"/api/sessions/{s['session_id']}/abandon", json={'event_id': eid()})
    assert r.json()['session']['outcome'] == 'abandoned'
    assert current(client) is None


def test_history_uses_snapshot(client, clock):
    made = make_plan(client)
    start(client)
    client.put('/api/routines/AM', json={'steps': [{'bottle_id': made[2]['bottle_id']}]})
    s2 = current(client)
    assert s2['total'] == 3 and s2['current']['bottle']['bottle_id'] == made[0]['bottle_id']


def test_current_returns_in_progress(client, clock):
    make_plan(client)
    s = start(client).json()['session']
    act(client, s, 'complete')
    got = client.get('/api/sessions/current').json()
    assert got['session']['session_id'] == s['session_id'] and got['session']['index'] == 1
    assert got['dock_online'] is False


def test_tag_repair_keeps_event_bottle(client, clock, env):
    made = make_plan(client)
    tap(client, made[0]['uid'])
    client.put(f"/api/bottles/{made[1]['bottle_id']}/tag", json={'uid': made[0]['uid']})
    rows = query(env, 'SELECT bottle_id FROM events WHERE tag_uid=? ORDER BY id', (made[0]['uid'],))
    assert rows[0][0] == made[0]['bottle_id']


def test_session_records_local_date(client, clock, env):
    make_plan(client)
    s = start(client).json()['session']
    assert query(env, 'SELECT local_date FROM sessions WHERE id=?', (s['session_id'],))[0][0] == '2026-11-16'


def test_latest_scan(client, clock):
    made = make_plan(client)
    assert client.get('/api/scans/latest').json() is None
    tap(client, 'AA:BB:CC:DD')
    tap(client, made[1]['uid'])
    latest = client.get('/api/scans/latest').json()
    assert latest['tag_uid'] == made[1]['uid'] and latest['bottle']['bottle_id'] == made[1]['bottle_id']


def test_done_right_after_matching_tap_succeeds(client, clock):
    # the phone still holds the pre-tap revision when the user presses Done
    made = make_plan(client)
    s = start(client).json()['session']
    tap(client, made[0]['uid'])
    r = act(client, s, 'complete')
    assert r.status_code == 200 and r.json()['session']['index'] == 1


def test_second_phone_same_step_still_409(client, clock):
    make_plan(client)
    s = start(client).json()['session']
    act(client, s, 'complete')
    assert act(client, s, 'skip', revision=s['revision'] + 1).status_code == 409
