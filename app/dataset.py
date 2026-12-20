"""The coursework dataset: the dock's SHT31 readings, Open-Meteo outdoor weather at home, and the
phone's positions with the weather at each (places.py).

coverage() says how complete each day is (used by scripts/collection_status.py);
export() writes the CSV files that go in the repo (used by export_data.py).
"""
import csv
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

DOCK_EVERY_S = 30        # firmware SAMPLE_INTERVAL_S
WEATHER_EVERY_S = 900    # weather_logger.py INTERVAL_SECONDS
DOCK_GAP_S = 5 * 60      # a dock gap longer than this is reported
WEATHER_GAP_S = 40 * 60  # two missed weather polls

SOURCES = {
    # sampled_at is when the dock measured it; timestamp is when the server received it, which can be
    # hours later after an outage (the dock queues samples), so the dataset always uses sampled_at.
    'dock': ('SELECT COALESCE(sampled_at, timestamp) AS t FROM readings ORDER BY t', DOCK_EVERY_S, DOCK_GAP_S),
    'weather': ('SELECT timestamp_utc FROM weather_readings ORDER BY timestamp_utc', WEATHER_EVERY_S, WEATHER_GAP_S),
}


def _ts(s):
    t = datetime.fromisoformat(s.replace('Z', '+00:00'))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def _times(conn, source):
    sql = SOURCES[source][0]
    try:
        return [_ts(r[0]) for r in conn.execute(sql)]
    except sqlite3.OperationalError:   # table not created yet
        return []


def coverage(conn, days=7, now=None):
    """Per UTC day for the last `days` days: samples, % of expected, longest gap.

    The current day counts only the time elapsed so far. Returns
    {'days': [...], 'latest': {source: datetime|None}, 'gaps': {source: [(start, end), ...]}}.
    """
    now = now or datetime.now(timezone.utc)
    first_day = (now - timedelta(days=days - 1)).date()
    out = {'days': [], 'latest': {}, 'gaps': {}}
    times = {s: _times(conn, s) for s in SOURCES}
    try:   # phone positions come irregularly (automation + leave/arrive), so only counted, no % or gaps
        positions = [_ts(r[0]) for r in conn.execute('SELECT recorded_at FROM locations')]
    except sqlite3.OperationalError:
        positions = []
    for source, ts in times.items():
        out['latest'][source] = ts[-1] if ts else None
        gap_s = SOURCES[source][2]
        window_start = datetime.combine(first_day, datetime.min.time(), timezone.utc)
        pts = [window_start] + [t for t in ts if t >= window_start] + [now]
        out['gaps'][source] = [(a, b) for a, b in zip(pts, pts[1:]) if (b - a).total_seconds() > gap_s]
    for i in range(days):
        day = first_day + timedelta(days=i)
        start = datetime.combine(day, datetime.min.time(), timezone.utc)
        end = min(start + timedelta(days=1), now)
        row = {'day': day.isoformat()}
        for source, ts in times.items():
            every = SOURCES[source][1]
            n = sum(1 for t in ts if start <= t < end)
            expected = max((end - start).total_seconds() / every, 1)
            row[source] = n
            row[source + '_pct'] = min(100, round(100 * n / expected))
        row['positions'] = sum(1 for t in positions if start <= t < end)
        out['days'].append(row)
    return out


def export(db_path, out_dir):
    """Write dock_readings.csv, weather_readings.csv, locations.csv and combined_15min.csv. Returns row counts."""
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    counts = {}
    with sqlite3.connect(db_path) as conn:
        dock = conn.execute(
            'SELECT COALESCE(sampled_at, timestamp) AS t, device_id, temperature, humidity, time_quality, '
            'COALESCE(received_at, timestamp) FROM readings ORDER BY t').fetchall()
        # source: 'live' poll, or 'backfill' (filled later from Open-Meteo history, app/weather_backfill.py)
        has_source = 'source' in [r[1] for r in conn.execute('PRAGMA table_info(weather_readings)')]
        weather = conn.execute(
            'SELECT timestamp_utc, weather_time_utc, latitude, longitude, temperature_c, humidity_percent, '
            + ('source' if has_source else "'live'") + ' FROM weather_readings ORDER BY timestamp_utc').fetchall()
        try:
            # Coordinates rounded to 2 decimals (about 1 km) before they go in a public repo.
            locations = conn.execute(
                'SELECT recorded_at, ROUND(latitude, 2), ROUND(longitude, 2), km_from_home, temperature_c, '
                'humidity_percent, uv_index FROM locations ORDER BY recorded_at').fetchall()
        except sqlite3.OperationalError:   # database from before the locations table
            locations = []
    counts['locations.csv'] = _write(out_dir / 'locations.csv',
        ['recorded_at_utc', 'latitude_2dp', 'longitude_2dp', 'km_from_home', 'temperature_c', 'humidity_percent',
         'uv_index'], locations)
    counts['dock_readings.csv'] = _write(out_dir / 'dock_readings.csv',
        ['timestamp_utc', 'device_id', 'temperature_c', 'humidity_percent', 'time_quality', 'received_at_utc'], dock)
    counts['weather_readings.csv'] = _write(out_dir / 'weather_readings.csv',
        ['timestamp_utc', 'weather_time_utc', 'latitude', 'longitude', 'temperature_c', 'humidity_percent',
         'source'], weather)

    # Both sources on one 15-minute grid: the mean of the dock samples in each slot,
    # and the weather poll made in it. Empty cells mean no data for that slot.
    slots = {}
    for ts, _dev, t, h, *_ in dock:
        s = slots.setdefault(_slot(ts), {'dt': [], 'dh': []})
        s['dt'].append(t)
        s['dh'].append(h)
    for ts, _wt, _lat, _lon, t, h, src in weather:
        s = slots.setdefault(_slot(ts), {'dt': [], 'dh': []})
        s['wt'], s['wh'], s['ws'] = t, h, src
    rows = []
    for slot in sorted(slots):
        s = slots[slot]
        mean = lambda v: round(sum(v) / len(v), 2) if v else ''
        rows.append([slot, mean(s['dt']), mean(s['dh']), len(s['dt']), s.get('wt', ''), s.get('wh', ''), s.get('ws', '')])
    counts['combined_15min.csv'] = _write(out_dir / 'combined_15min.csv',
        ['slot_start_utc', 'dock_temperature_c', 'dock_humidity_percent', 'dock_samples',
         'outdoor_temperature_c', 'outdoor_humidity_percent', 'outdoor_source'], rows)
    return counts


def _slot(ts):
    t = _ts(ts).astimezone(timezone.utc)
    return t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0).isoformat()


def _write(path, header, rows):
    with open(path, 'w', newline='', encoding='utf-8') as f:
        w = csv.writer(f)
        w.writerow(header)
        w.writerows(rows)
    return len(rows)
