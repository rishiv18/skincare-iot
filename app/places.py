"""Where the user has been during the day, and the weather their skin met there.

The iPhone sends its position (a Shortcuts automation, every couple of hours, over Tailscale) to
POST /api/locations. Each position is stored with the Open-Meteo weather for that place and hour
(temperature, humidity, UV index), so this is a third time series next to the dock's indoor readings
and the home weather logger. conditions.py uses it: the routine's "outside" is where the phone is,
and the evening routine looks back at the day's exposure.
"""
import math
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests

from app import clock

def _home() -> tuple[float, float]:
    """Home: SKINCARE_LAT/SKINCARE_LON if set, else the git-ignored file .home ("lat,lon", so the exact
    address stays out of the public repo), else the weather logger's Harrow point."""
    if os.environ.get('SKINCARE_LAT') and os.environ.get('SKINCARE_LON'):
        return float(os.environ['SKINCARE_LAT']), float(os.environ['SKINCARE_LON'])
    path = Path(__file__).resolve().parent.parent / '.home'
    if path.exists():
        lat, lon = (float(x) for x in path.read_text().strip().split(','))
        return lat, lon
    return 51.5806, -0.3417


HOME_LAT, HOME_LON = _home()
AWAY_KM = 1.0                 # further than this from home counts as "out"
FRESH = timedelta(hours=3)    # an older position says nothing about where the phone is now
GAP_CAP = timedelta(hours=2)  # time out is counted between positions, at most this much per gap
FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'


def km_between(lat1, lon1, lat2, lon2) -> float:
    """Great-circle distance (haversine)."""
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 6371.0 * 2 * math.asin(math.sqrt(a))


def point_weather(lat: float, lon: float, when: datetime) -> dict | None:
    """Open-Meteo's hourly temperature, humidity and UV index at a place for the hour of `when`.
    Works for past hours too (the forecast API keeps recent days), so missed fetches can be filled later."""
    when = when.astimezone(timezone.utc)
    day = when.date().isoformat()
    try:
        r = requests.get(FORECAST_URL, timeout=8, params={
            'latitude': round(lat, 3), 'longitude': round(lon, 3), 'timezone': 'GMT',
            'hourly': 'temperature_2m,relative_humidity_2m,uv_index', 'start_date': day, 'end_date': day})
        r.raise_for_status()
        hourly = r.json()['hourly']
        i = when.hour
        t, h, uv = hourly['temperature_2m'][i], hourly['relative_humidity_2m'][i], hourly['uv_index'][i]
    except (requests.RequestException, ValueError, KeyError, IndexError, TypeError):
        return None
    if t is None or h is None:
        return None
    return {'temperature_c': t, 'humidity': h, 'uv_index': uv, 'weather_time': hourly['time'][i] + ':00+00:00'}


def add(conn, lat: float, lon: float, recorded_at: datetime, accuracy_m=None, source='shortcuts') -> dict:
    now = clock.utcnow()
    km = round(km_between(HOME_LAT, HOME_LON, lat, lon), 2)
    w = point_weather(lat, lon, recorded_at) or {}
    cur = conn.execute(
        'INSERT INTO locations(recorded_at, received_at, latitude, longitude, accuracy_m, km_from_home, source, '
        'temperature_c, humidity_percent, uv_index, weather_time) VALUES (?,?,?,?,?,?,?,?,?,?,?)',
        (clock.iso(recorded_at), clock.iso(now), lat, lon, accuracy_m, km, source,
         w.get('temperature_c'), w.get('humidity'), w.get('uv_index'), w.get('weather_time')))
    return row(conn, cur.lastrowid)


def fill_missing(conn, limit: int = 5) -> int:
    """Fetch the weather for positions saved while Open-Meteo couldn't be reached."""
    filled = 0
    for r in conn.execute('SELECT id, latitude, longitude, recorded_at FROM locations '
                          'WHERE temperature_c IS NULL ORDER BY id DESC LIMIT ?', (limit,)).fetchall():
        w = point_weather(r['latitude'], r['longitude'], clock.parse(r['recorded_at']))
        if w:
            conn.execute('UPDATE locations SET temperature_c=?, humidity_percent=?, uv_index=?, weather_time=? '
                         'WHERE id=?', (w['temperature_c'], w['humidity'], w['uv_index'], w['weather_time'], r['id']))
            filled += 1
    return filled


def row(conn, location_id: int) -> dict:
    return dict(conn.execute('SELECT * FROM locations WHERE id=?', (location_id,)).fetchone())


def between(conn, start: datetime, end: datetime) -> list[dict]:
    return [dict(r) for r in conn.execute(
        'SELECT * FROM locations WHERE recorded_at >= ? AND recorded_at < ? ORDER BY recorded_at',
        (clock.iso(start), clock.iso(end)))]


def latest(conn, now: datetime) -> dict | None:
    """The newest position if it is fresh enough to say where the phone is now."""
    r = conn.execute('SELECT * FROM locations WHERE recorded_at <= ? ORDER BY recorded_at DESC LIMIT 1',
                     (clock.iso(now),)).fetchone()
    if not r or now - clock.parse(r['recorded_at']) > FRESH:
        return None
    return dict(r)


def exposure(rows: list[dict], end: datetime) -> dict | None:
    """What the skin met while out (positions more than AWAY_KM from home): hours out, coldest, driest,
    strongest UV. Time out is estimated from the gaps between positions (capped), so it is approximate."""
    away = [r for r in rows if (r['km_from_home'] or 0) > AWAY_KM]
    if not away:
        return None
    hours = 0.0
    for a, b in zip(rows, rows[1:] + [None]):
        if (a['km_from_home'] or 0) > AWAY_KM:
            stop = clock.parse(b['recorded_at']) if b else min(end, clock.parse(a['recorded_at']) + GAP_CAP)
            hours += min(stop - clock.parse(a['recorded_at']), GAP_CAP).total_seconds() / 3600
    pick = lambda key, f: f((r[key] for r in away if r[key] is not None), default=None)
    return {'positions': len(away), 'hours_out': round(hours, 1), 'max_km': max(r['km_from_home'] for r in away),
            'min_temperature_c': pick('temperature_c', min), 'min_humidity': pick('humidity_percent', min),
            'max_uv': pick('uv_index', max)}
