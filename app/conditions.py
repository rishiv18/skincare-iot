"""Conditions a routine is chosen for. Every value may be missing; callers must cope with None.

- place:    where the phone is (places.py, the iPhone automation); home when there is no recent position.
- outdoor:  the weather where the phone is: the hourly weather saved with its latest position when out,
            else the home weather logger (weather_logger.py).
- indoor:   the dock's SHT31 (the bathroom shelf).
- uv_index: today's maximum UV at that place (Open-Meteo, cached per day and ~10 km square).
- exposure: what the skin met while out today (hours out, coldest, driest, strongest UV); the evening
            routine uses it.
"""
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

import requests

from app import clock, places
from app.config import get_settings

LATITUDE, LONGITUDE = places.HOME_LAT, places.HOME_LON
FORECAST_URL = 'https://api.open-meteo.com/v1/forecast'
OUTDOOR_MAX_AGE = timedelta(hours=3)
INDOOR_MAX_AGE = timedelta(hours=1)

_uv_cache: dict[tuple, float | None] = {}


def _table_exists(conn, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def place(conn, now=None) -> dict:
    now = now or clock.utcnow()
    loc = places.latest(conn, now) if _table_exists(conn, 'locations') else None
    if not loc:
        return {'away': False, 'latitude': LATITUDE, 'longitude': LONGITUDE, 'km_from_home': None, 'location': None}
    return {'away': (loc['km_from_home'] or 0) > places.AWAY_KM, 'latitude': loc['latitude'],
            'longitude': loc['longitude'], 'km_from_home': loc['km_from_home'], 'location': loc}


def outdoor(conn, where: dict | None = None) -> dict | None:
    loc = (where or {}).get('location')
    if where and where['away'] and loc and loc['temperature_c'] is not None:
        return {'temperature_c': loc['temperature_c'], 'humidity': loc['humidity_percent'],
                'where': f"{loc['km_from_home']:.0f} km from home"}
    if not _table_exists(conn, 'weather_readings'):
        return None
    r = conn.execute('SELECT timestamp_utc, temperature_c, humidity_percent FROM weather_readings '
                     'ORDER BY id DESC LIMIT 1').fetchone()
    if not r or clock.utcnow() - clock.parse(r['timestamp_utc']) > OUTDOOR_MAX_AGE:
        return None
    return {'temperature_c': r['temperature_c'], 'humidity': r['humidity_percent'], 'where': 'home'}


def indoor(conn) -> dict | None:
    r = conn.execute('SELECT sampled_at, temperature, humidity FROM readings WHERE sampled_at IS NOT NULL '
                     'ORDER BY sampled_at DESC LIMIT 1').fetchone()
    if not r or clock.utcnow() - clock.parse(r['sampled_at']) > INDOOR_MAX_AGE:
        return None
    return {'temperature_c': r['temperature'], 'humidity': r['humidity']}


def uv_index(day: date, lat: float = LATITUDE, lon: float = LONGITUDE) -> float | None:
    """Today's maximum UV index at a place; None if Open-Meteo can't be reached (callers then assume sun protection)."""
    key = (day.isoformat(), round(lat, 1), round(lon, 1))
    if key not in _uv_cache:
        try:
            r = requests.get(FORECAST_URL, timeout=5, params={
                'latitude': lat, 'longitude': lon, 'daily': 'uv_index_max', 'timezone': 'auto',
                'start_date': key[0], 'end_date': key[0]})
            r.raise_for_status()
            _uv_cache[key] = (r.json().get('daily', {}).get('uv_index_max') or [None])[0]
        except (requests.RequestException, ValueError, KeyError, IndexError):
            return None                                   # don't cache failures: try again next time
    return _uv_cache[key]


def exposure(conn, day: date, now=None) -> dict | None:
    """Today's time out (local day, up to now)."""
    if not _table_exists(conn, 'locations'):
        return None
    now = now or clock.utcnow()
    start = datetime.combine(day, time.min, ZoneInfo(get_settings().tz))
    return places.exposure(places.between(conn, start, now + timedelta(minutes=1)), now)


def current(conn, day: date) -> dict:
    where = place(conn)
    return {'outdoor': outdoor(conn, where), 'indoor': indoor(conn),
            'uv_index': uv_index(day, where['latitude'], where['longitude']),
            'place': {k: where[k] for k in ('away', 'km_from_home')}, 'exposure': exposure(conn, day)}
