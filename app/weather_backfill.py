"""Fill gaps in the outdoor weather series from Open-Meteo's recent 15-minute history.

weather_logger.py records the "current" Open-Meteo value every 15 min, so nothing is recorded while
the laptop sleeps. Open-Meteo keeps the same 15-minute values for past days, so a missed slot can be
filled afterwards. Filled rows have source = 'backfill' (live polls: 'live'), so the dataset and the
report can tell them apart.
"""
from datetime import datetime, timedelta, timezone

import requests

API_URL = 'https://api.open-meteo.com/v1/forecast'
SLOT = timedelta(minutes=15)


def ensure_source_column(conn):
    cols = [r[1] for r in conn.execute('PRAGMA table_info(weather_readings)')]
    if 'source' not in cols:
        conn.execute("ALTER TABLE weather_readings ADD COLUMN source TEXT NOT NULL DEFAULT 'live'")


def _slot_key(t):
    return t.astimezone(timezone.utc).strftime('%Y-%m-%dT%H:%M')


def fetch(lat, lon, past_days):
    """{'YYYY-MM-DDTHH:MM' (UTC): (temperature_c, humidity_percent)} for the last past_days days."""
    r = requests.get(API_URL, params={
        'latitude': lat, 'longitude': lon, 'timezone': 'GMT',
        'minutely_15': 'temperature_2m,relative_humidity_2m',
        'past_days': past_days, 'forecast_days': 1}, timeout=30)
    r.raise_for_status()
    m = r.json()['minutely_15']
    return {t: (tc, rh) for t, tc, rh in zip(m['time'], m['temperature_2m'], m['relative_humidity_2m'])
            if tc is not None and rh is not None}


def backfill(conn, lat, lon, start, end, history):
    """Insert a 'backfill' row for each 15-min slot in [start, end) with no row yet.

    history is what fetch() returns. A slot counts as filled if any row's weather_time_utc is in it.
    Returns {'filled': n, 'missing_history': n, 'compared': n, 'mean_abs_diff_c': x, 'mean_abs_diff_rh': x}:
    the comparison is backfill history vs the live polls in the same slots, as an accuracy check.
    """
    ensure_source_column(conn)
    have, live = set(), {}
    for wt, tc, rh, src in conn.execute(
            'SELECT weather_time_utc, temperature_c, humidity_percent, source FROM weather_readings'):
        t = datetime.fromisoformat(wt.replace('Z', '+00:00'))
        t = t.replace(tzinfo=t.tzinfo or timezone.utc)
        t = t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)
        have.add(_slot_key(t))
        if src == 'live':
            live[_slot_key(t)] = (tc, rh)
    filled = missing = 0
    t = start.astimezone(timezone.utc)
    t = t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)
    while t < end:
        k = _slot_key(t)
        if k not in have:
            if k in history:
                tc, rh = history[k]
                conn.execute(
                    'INSERT INTO weather_readings (timestamp_utc, weather_time_utc, latitude, longitude, '
                    "temperature_c, humidity_percent, source) VALUES (?, ?, ?, ?, ?, ?, 'backfill')",
                    (t.isoformat(), k + '+00:00', lat, lon, tc, rh))
                filled += 1
            else:
                missing += 1
        t += SLOT
    pairs = [(live[k], history[k]) for k in live if k in history]
    n = len(pairs)
    return {
        'filled': filled, 'missing_history': missing, 'compared': n,
        'mean_abs_diff_c': round(sum(abs(a[0] - b[0]) for a, b in pairs) / n, 2) if n else None,
        'mean_abs_diff_rh': round(sum(abs(a[1] - b[1]) for a, b in pairs) / n, 1) if n else None,
    }
