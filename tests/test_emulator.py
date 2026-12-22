import pytest

from tests.conftest import Clock, make_plan
from tools.dock_emulator import DockEmulator, render


@pytest.fixture
def clock(monkeypatch):
    return Clock(monkeypatch)


def transport_for(client):
    def transport(method, path, json=None, params=None):
        r = client.request(method, path, json=json, params=params)
        r.raise_for_status()
        return r.json()
    return transport


def test_emulator_full_routine(client, clock):
    made = make_plan(client)
    dock = DockEmulator('http://test', 'test-key', transport=transport_for(client))
    s = client.post('/api/sessions', json={'routine': 'AM', 'event_id': 'e1'}).json()['session']
    assert dock.poll_cue()['led_position'] == 0
    assert render(dock.cue, 5) == '[*][ ][ ][ ][ ]  guide'
    assert dock.tap(made[0]['uid'])['result'] == 'match'
    client.post(f"/api/sessions/{s['session_id']}/steps/{s['current']['step_id']}/complete",
                json={'event_id': 'e2', 'revision': 2})
    assert dock.poll_cue()['led_position'] == 1


def test_emulator_tap_echoes_session(client, clock):
    made = make_plan(client)
    sent = []
    inner = transport_for(client)

    def spy(method, path, json=None, params=None):
        sent.append((path, json))
        return inner(method, path, json, params)

    dock = DockEmulator('http://test', 'test-key', device_id='emu', transport=spy)
    client.post('/api/sessions', json={'routine': 'AM', 'event_id': 'e1'})
    cue = dock.poll_cue()
    dock.tap(made[0]['uid'])
    dock.tap(made[0]['uid'])
    taps = [body for path, body in sent if path == '/api/scans']
    assert taps[0]['session_id'] == cue['session_id'] and taps[0]['step_id'] == cue['step_id']
    assert taps[0]['revision'] == cue['revision']
    assert taps[0]['event_id'] != taps[1]['event_id']
    assert taps[0]['event_id'].startswith('emu-')


def test_emulator_sends_reading(client, clock, env):
    dock = DockEmulator('http://test', 'test-key', transport=transport_for(client))
    assert {k: v for k, v in (dock.send_reading(21.0, 55.0)).items() if k != 'power'} == {'saved': 1, 'duplicates': 0}


def test_render_strip():
    assert render({'state': 'idle', 'led_position': None}, 3) == '[ ][ ][ ]  idle'
    assert render({'state': 'wrong', 'led_position': 2}, 3) == '[ ][ ][!]  wrong'
    assert render({'state': 'selected', 'led_position': 1}, 3) == '[ ][#][ ]  selected'
    assert render({'state': 'done', 'led_position': None}, 3) == '[~][~][~]  done'
