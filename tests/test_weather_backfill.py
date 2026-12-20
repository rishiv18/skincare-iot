import csv
import sqlite3
from datetime import datetime, timezone

from app import dataset, weather_backfill

T0 = datetime(2026, 12, 18, 20, 0, tzinfo=timezone.utc)


def make_db(path=':memory:'):
    conn = sqlite3.connect(path)
    conn.execute('CREATE TABLE weather_readings (id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp_utc TEXT NOT NULL, '
                 'weather_time_utc TEXT NOT NULL, latitude REAL NOT NULL, longitude REAL NOT NULL, '
                 'temperature_c REAL NOT NULL, humidity_percent REAL NOT NULL)')
    # live polls at 20:08 and 20:23 (weather times 20:00 and 20:15), then the laptop slept
    for ts, wt, tc in [('2026-12-18T20:08:16+00:00', '2026-12-18T20:00+00:00', 8.3),
                       ('2026-12-18T20:23:16+00:00', '2026-12-18T20:15+00:00', 8.4)]:
        conn.execute('INSERT INTO weather_readings (timestamp_utc, weather_time_utc, latitude, longitude, '
                     'temperature_c, humidity_percent) VALUES (?, ?, 51.58, -0.34, ?, 85)', (ts, wt, tc))
    return conn


HISTORY = {'2026-12-18T20:00': (8.5, 84), '2026-12-18T20:15': (8.4, 86), '2026-12-18T20:30': (8.6, 87),
           '2026-12-18T20:45': (8.7, 88)}   # 21:00 has no history


def test_fills_only_empty_slots_and_marks_them():
    conn = make_db()
    r = weather_backfill.backfill(conn, 51.58, -0.34, T0, datetime(2026, 12, 18, 21, 15, tzinfo=timezone.utc),
                                  HISTORY)
    assert r['filled'] == 2 and r['missing_history'] == 1
    rows = conn.execute('SELECT weather_time_utc, temperature_c, source FROM weather_readings '
                        'ORDER BY weather_time_utc').fetchall()
    assert rows == [('2026-12-18T20:00+00:00', 8.3, 'live'), ('2026-12-18T20:15+00:00', 8.4, 'live'),
                    ('2026-12-18T20:30+00:00', 8.6, 'backfill'), ('2026-12-18T20:45+00:00', 8.7, 'backfill')]
    # accuracy check uses live polls only: |8.3-8.5| and |8.4-8.4| -> 0.1 C; |85-84|, |85-86| -> 1 % RH
    assert r['compared'] == 2 and r['mean_abs_diff_c'] == 0.1 and r['mean_abs_diff_rh'] == 1.0


def test_running_twice_adds_nothing():
    conn = make_db()
    end = datetime(2026, 12, 18, 21, 0, tzinfo=timezone.utc)
    weather_backfill.backfill(conn, 51.58, -0.34, T0, end, HISTORY)
    r = weather_backfill.backfill(conn, 51.58, -0.34, T0, end, HISTORY)
    assert r['filled'] == 0 and r['compared'] == 2   # backfilled rows aren't compared with themselves


def test_export_carries_the_source(tmp_path):
    db = tmp_path / 'd.db'
    conn = make_db(str(db))
    conn.execute('CREATE TABLE readings (id INTEGER PRIMARY KEY, timestamp TEXT, sampled_at TEXT, received_at TEXT, '
                 'device_id TEXT, temperature REAL, humidity REAL, time_quality TEXT)')
    weather_backfill.backfill(conn, 51.58, -0.34, T0, datetime(2026, 12, 18, 20, 45, tzinfo=timezone.utc), HISTORY)
    conn.commit()
    conn.close()
    dataset.export(db, tmp_path / 'out')
    with open(tmp_path / 'out' / 'combined_15min.csv', encoding='utf-8') as f:
        rows = list(csv.DictReader(f))
    assert [r['outdoor_source'] for r in rows] == ['live', 'live', 'backfill']
    with open(tmp_path / 'out' / 'weather_readings.csv', encoding='utf-8') as f:
        assert [r['source'] for r in csv.DictReader(f)] == ['live', 'live', 'backfill']
