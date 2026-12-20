import pytest
from fastapi.testclient import TestClient


def test_health_ok(client):
    r = client.get('/api/health/auth')
    assert r.status_code == 200
    assert r.json()['ok'] is True


def test_wrong_key(client):
    r = client.get('/api/health/auth', headers={'X-API-Key': 'nope'})
    assert r.status_code == 401


def test_missing_key(client):
    r = client.get('/api/health/auth', headers={'X-API-Key': ''})
    assert r.status_code == 401


def test_key_unset(env, monkeypatch):
    monkeypatch.delenv('SKINCARE_API_KEY')
    from app.main import create_app
    with TestClient(create_app()) as c:
        r = c.get('/api/health/auth', headers={'X-API-Key': 'anything'})
    assert r.status_code == 503
    assert r.json()['detail'] == 'SKINCARE_API_KEY is not set on the server'


def test_dock_only_blocks_ui_routes(env, monkeypatch):
    monkeypatch.setenv('SKINCARE_DOCK_ONLY', '1')
    from app.main import create_app
    with TestClient(create_app(), headers={'X-API-Key': 'test-key'}) as c:
        assert c.get('/api/health/auth').status_code == 403
        assert c.get('/').status_code == 403
        assert c.get('/api/dock/cue', params={'device_id': 'd1'}).status_code == 200
        # the iPhone location automation uses the dock port over Tailscale
        assert c.post('/api/locations', json={'latitude': 51.5, 'longitude': -0.3}).status_code == 200
        assert c.get('/api/locations').status_code == 200
        assert c.post('/api/scale/report', json={'kind': 'auto_zero', 'ok': True}).status_code == 200
        assert c.post('/api/scale/zero').status_code == 403       # requests come from the app port only


def test_index_still_served(client):
    assert client.get('/').status_code == 200
