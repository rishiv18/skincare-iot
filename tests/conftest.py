import os
import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
# Tests use a fixed home, not the developer's git-ignored .home file.
os.environ['SKINCARE_LAT'], os.environ['SKINCARE_LON'] = '51.5806', '-0.3417'
# Frozen copy of the real DB as it was before the v1 migration (the live DB keeps growing).
REAL_DB = REPO / 'tests' / 'fixtures' / 'skincare_v0.db'
KEY = 'test-key'


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = tmp_path / 'test.db'
    monkeypatch.setenv('SKINCARE_DB', str(db))
    monkeypatch.setenv('SKINCARE_API_KEY', KEY)
    monkeypatch.delenv('SKINCARE_DOCK_ONLY', raising=False)
    monkeypatch.delenv('LED_POSITIONS', raising=False)
    monkeypatch.setenv('SKINCARE_COVERAGE_STEP', '0')   # routine tests without the Apply camera; see test_step_coverage
    return db


@pytest.fixture
def client(env):
    from app.main import create_app
    with TestClient(create_app(), headers={'X-API-Key': KEY}) as c:
        yield c


@pytest.fixture
def real_db_copy(tmp_path):
    dest = tmp_path / 'real.db'
    shutil.copy(REAL_DB, dest)
    return dest


def query(db_path, sql, args=()):
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(sql, args).fetchall()
    finally:
        conn.close()


def make_plan(client, n=3, routine='AM', required=True):
    """Create n paired bottles (uids 04:00:00:0i, LED i) and a routine using them in order."""
    made = []
    for i in range(n):
        p = client.post('/api/products', json={'name': f'Product {i}', 'category': 'Other'}).json()
        b = client.post('/api/bottles', json={'product_id': p['id'], 'led_position': i}).json()
        uid = f'04:00:00:0{i}'
        client.put(f"/api/bottles/{b['bottle_id']}/tag", json={'uid': uid})
        made.append({'bottle_id': b['bottle_id'], 'uid': uid, 'name': p['name']})
    steps = [{'bottle_id': m['bottle_id'], 'required': required} for m in made]
    assert client.put(f'/api/routines/{routine}', json={'steps': steps}).status_code == 200
    return made


class Clock:
    """Controllable replacement for app.clock.utcnow (starts Monday 2026-11-16 07:00 UTC)."""

    def __init__(self, monkeypatch):
        from datetime import datetime, timezone
        from app import clock
        self.now = datetime(2026, 11, 16, 7, 0, tzinfo=timezone.utc)
        monkeypatch.setattr(clock, 'utcnow', lambda: self.now)

    def advance(self, **delta):
        from datetime import timedelta
        self.now += timedelta(**delta)


@pytest.fixture(autouse=True)
def no_uv_forecast(monkeypatch):
    """Tests never call Open-Meteo; an unknown UV index means sunscreen counts as required."""
    from app import conditions
    monkeypatch.setattr(conditions, 'uv_index', lambda day, *place: None)


@pytest.fixture(autouse=True)
def no_point_weather(monkeypatch):
    """Tests never call Open-Meteo for phone positions; tests that need weather patch places.point_weather."""
    from app import places
    monkeypatch.setattr(places, 'point_weather', lambda lat, lon, when: None)
