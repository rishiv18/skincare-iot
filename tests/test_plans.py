from datetime import date

from app import plans
from app.db import connect
from tests.conftest import query

MONDAY = date(2026, 11, 16)


def bottles(client, n):
    out = []
    for i in range(n):
        p = client.post('/api/products', json={'name': f'P{i}'}).json()
        out.append(client.post('/api/bottles', json={'product_id': p['id'], 'led_position': i}).json()['bottle_id'])
    return out


def test_put_replaces_and_versions(client, env):
    a, b = bottles(client, 2)
    client.put('/api/routines/AM', json={'steps': [{'bottle_id': a}, {'bottle_id': b}]})
    r = client.put('/api/routines/AM', json={'steps': [{'bottle_id': b, 'required': False, 'timer_seconds': 60}]})
    assert r.status_code == 200
    got = client.get('/api/routines/AM').json()
    assert got['routine'] == 'AM'
    assert [(s['bottle']['bottle_id'], s['required'], s['timer_seconds'], s['position']) for s in got['steps']] \
        == [(b, False, 60, 0)]
    assert query(env, "SELECT COUNT(*) FROM plan_versions WHERE routine='AM'")[0][0] == 2


def test_routines_are_independent(client):
    a, b = bottles(client, 2)
    client.put('/api/routines/AM', json={'steps': [{'bottle_id': a}]})
    client.put('/api/routines/PM', json={'steps': [{'bottle_id': b}]})
    assert [s['bottle']['bottle_id'] for s in client.get('/api/routines/AM').json()['steps']] == [a]


def test_bad_routine_name_422(client):
    assert client.get('/api/routines/NOON').status_code == 422


def test_due_steps_respects_weekday_mask(client, env):
    a, b = bottles(client, 2)
    client.put('/api/routines/PM', json={'steps': [{'bottle_id': a, 'days': '0111111'}, {'bottle_id': b}]})
    conn = connect(str(env))
    assert [s['bottle_id'] for s in plans.due_steps(conn, 'PM', MONDAY)] == [b]
    assert [s['bottle_id'] for s in plans.due_steps(conn, 'PM', date(2026, 11, 17))] == [a, b]
    conn.close()


def test_duplicate_bottle_422(client):
    a, = bottles(client, 1)
    assert client.put('/api/routines/AM', json={'steps': [{'bottle_id': a}, {'bottle_id': a}]}).status_code == 422


def test_unknown_bottle_422(client):
    assert client.put('/api/routines/AM', json={'steps': [{'bottle_id': 999}]}).status_code == 422


def test_bad_days_422(client):
    a, = bottles(client, 1)
    assert client.put('/api/routines/AM', json={'steps': [{'bottle_id': a, 'days': '11'}]}).status_code == 422


def test_finished_bottle_not_due(client, env):
    a, b = bottles(client, 2)
    client.put('/api/routines/AM', json={'steps': [{'bottle_id': a}, {'bottle_id': b}]})
    client.patch(f'/api/bottles/{a}', json={'status': 'finished'})
    conn = connect(str(env))
    assert [s['bottle_id'] for s in plans.due_steps(conn, 'AM', MONDAY)] == [b]
    conn.close()


def test_today_lists_due_steps(client, monkeypatch):
    a, b = bottles(client, 2)
    client.put('/api/routines/AM', json={'steps': [{'bottle_id': a}]})
    client.put('/api/routines/PM', json={'steps': [{'bottle_id': b, 'days': '0000000'}]})
    monkeypatch.setattr(plans, 'local_today', lambda settings: MONDAY)
    t = client.get('/api/today').json()
    assert t['local_date'] == '2026-11-16'
    assert [s['bottle']['bottle_id'] for s in t['AM']] == [a]
    assert t['PM'] == []


def test_retiring_bottle_removes_it_from_plans(client, env):
    a, b = bottles(client, 2)
    client.put('/api/routines/AM', json={'steps': [{'bottle_id': a}, {'bottle_id': b}]})
    client.put('/api/routines/PM', json={'steps': [{'bottle_id': a}]})
    client.patch(f'/api/bottles/{a}', json={'status': 'finished'})
    assert [s['bottle']['bottle_id'] for s in client.get('/api/routines/AM').json()['steps']] == [b]
    assert client.get('/api/routines/PM').json()['steps'] == []
    assert query(env, "SELECT COUNT(*) FROM plan_versions")[0][0] == 4
    # the remaining plan can still be saved
    assert client.put('/api/routines/AM', json={'steps': [{'bottle_id': b}]}).status_code == 200
