from datetime import datetime, timezone

from app import clock, power
from app.config import get_settings
from app.db import connect

SAMPLE = {'sample_id': 'p-1', 'seq': 1, 'temperature': 21.0, 'humidity': 50.0}


def conn_of(env):
    return connect(str(env))


def test_reply_carries_mode_and_dock_reports_it(client, env, monkeypatch):
    r = client.post('/api/readings/batch', json={'device_id': 'dock', 'samples': [SAMPLE], 'power': 'standby'})
    assert r.status_code == 200 and r.json()['power'] in ('on', 'standby')
    c = conn_of(env)
    assert c.execute("SELECT power FROM devices WHERE device_id='dock'").fetchone()['power'] == 'standby'


def test_setting_overrides_and_app_wakes(client, env):
    client.post('/api/readings/batch', json={'device_id': 'dock', 'samples': [SAMPLE], 'power': 'standby'})
    assert client.put('/api/dock/power', json={'setting': 'standby'}).json()['desired'] == 'standby'
    assert client.post('/api/readings/batch', json={'device_id': 'dock', 'samples': [{**SAMPLE, 'sample_id': 'p-2'}],
                                                    'power': 'standby'}).json()['power'] == 'standby'
    st = client.put('/api/dock/power', json={'setting': 'auto'}).json()
    # the app just asked for /api/dock/power... /api/sessions/current marks the app as open -> on
    cur = client.get('/api/sessions/current').json()
    assert cur['dock_power']['desired'] == 'on' and cur['dock_power']['reason'] == 'app open'
    assert cur['dock_power']['waking'] is True and cur['dock_online'] is True
    assert client.put('/api/dock/power', json={'setting': 'off'}).status_code == 422


def test_quiet_time_is_standby_and_routine_time_is_on(env, client):
    c = conn_of(env)
    s = get_settings()
    night = datetime(2026, 12, 21, 3, 0, tzinfo=timezone.utc)        # 03:00 London
    morning = datetime(2026, 12, 21, 7, 30, tzinfo=timezone.utc)
    assert power.desired(c, s, night) == ('standby', 'quiet time')
    assert power.desired(c, s, morning) == ('on', 'routine time')


def test_standby_dock_counts_as_online_between_uploads(env, client):
    c = conn_of(env)
    s = get_settings()
    seen = clock.utcnow()
    c.execute("INSERT INTO devices(device_id, last_seen, power) VALUES ('dock', ?, 'standby')", (clock.iso(seen),))
    from datetime import timedelta
    assert power.online(c, s, seen + timedelta(seconds=40))          # standby: uploads every 30 s
    assert not power.online(c, s, seen + timedelta(seconds=90))
    c.execute("UPDATE devices SET power='on'")
    assert not power.online(c, s, seen + timedelta(seconds=40))      # awake: expected every second
