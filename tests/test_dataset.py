import csv
import sqlite3
from datetime import datetime, timedelta, timezone

from app import dataset

NOW = datetime(2026, 12, 15, 12, 0, tzinfo=timezone.utc)


def make_db(path):
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE readings (timestamp TEXT, device_id TEXT, temperature REAL, humidity REAL, '
                 'time_quality TEXT, received_at TEXT, sampled_at TEXT)')
    conn.execute('CREATE TABLE weather_readings (timestamp_utc TEXT, weather_time_utc TEXT, latitude REAL, '
                 'longitude REAL, temperature_c REAL, humidity_percent REAL)')
    return conn


def add_dock(conn, start, n, every=30):
    for i in range(n):
        t = (start + timedelta(seconds=every * i)).isoformat()
        conn.execute('INSERT INTO readings VALUES (?,?,?,?,?,?,?)', (t, 'esp', 20 + i % 2, 50.0, 'synced', t, t))


def add_weather(conn, start, n):
    for i in range(n):
        t = (start + timedelta(minutes=15 * i)).isoformat()
        conn.execute('INSERT INTO weather_readings VALUES (?,?,?,?,?,?)', (t, t, 51.5, -0.3, 5.0, 80.0))


def test_full_day_is_100_percent_and_gap_found(tmp_path):
    conn = make_db(tmp_path / 'd.db')
    day = datetime(2026, 12, 14, tzinfo=timezone.utc)
    add_dock(conn, day, 2880)
    add_weather(conn, day, 96)
    cov = dataset.coverage(conn, days=2, now=NOW)
    yesterday, today = cov['days']
    assert yesterday['dock_pct'] == 100 and yesterday['weather_pct'] == 100
    assert today['dock'] == 0
    # nothing since midnight: one gap from the last sample to now
    (start, end), = cov['gaps']['dock']
    assert end == NOW and start == day + timedelta(seconds=30 * 2879)


def test_missing_tables_give_empty_coverage(tmp_path):
    conn = sqlite3.connect(tmp_path / 'e.db')
    cov = dataset.coverage(conn, days=1, now=NOW)
    assert cov['latest'] == {'dock': None, 'weather': None}
    assert cov['days'][0]['dock'] == 0


def test_export_writes_both_sources_on_15_min_grid(tmp_path):
    db = tmp_path / 'x.db'
    conn = make_db(db)
    start = datetime(2026, 12, 14, 10, 0, tzinfo=timezone.utc)
    add_dock(conn, start, 60)      # 30 min of samples: two 15-min slots
    add_weather(conn, start, 2)
    conn.commit()
    conn.close()
    counts = dataset.export(db, tmp_path / 'out')
    assert counts == {'locations.csv': 0, 'dock_readings.csv': 60, 'weather_readings.csv': 2, 'combined_15min.csv': 2}
    rows = list(csv.DictReader(open(tmp_path / 'out' / 'combined_15min.csv', encoding='utf-8')))
    assert rows[0]['slot_start_utc'] == '2026-12-14T10:00:00+00:00'
    assert rows[0]['dock_samples'] == '30' and rows[0]['dock_temperature_c'] == '20.5'
    assert rows[1]['outdoor_temperature_c'] == '5.0'


def test_queued_samples_use_their_sampled_time(tmp_path):
    """After an outage the dock uploads hours of queued samples at once: they must keep their own times."""
    conn = make_db(tmp_path / 'q.db')
    arrived = NOW.isoformat()
    for i in range(120):   # one hour sampled before the server came back, all received at NOW
        sampled = (NOW - timedelta(hours=1) + timedelta(seconds=30 * i)).isoformat()
        conn.execute('INSERT INTO readings VALUES (?,?,?,?,?,?,?)', (arrived, 'esp', 20, 50, 'synced', arrived, sampled))
    cov = dataset.coverage(conn, days=1, now=NOW)
    assert cov['days'][0]['dock'] == 120
    assert not [g for g in cov['gaps']['dock'] if g[0] >= NOW - timedelta(hours=1)]
