import shutil
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

REPO = Path(__file__).resolve().parent.parent
REAL_DB = REPO / 'skincare_data.db'
KEY = 'test-key'


@pytest.fixture
def env(tmp_path, monkeypatch):
    db = tmp_path / 'test.db'
    monkeypatch.setenv('SKINCARE_DB', str(db))
    monkeypatch.setenv('SKINCARE_API_KEY', KEY)
    monkeypatch.delenv('SKINCARE_DOCK_ONLY', raising=False)
    monkeypatch.delenv('LED_POSITIONS', raising=False)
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
