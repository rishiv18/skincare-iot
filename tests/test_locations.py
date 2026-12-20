"""Phone positions (app/places.py, /api/locations) and how they change the routine."""
from datetime import datetime, timedelta, timezone

import pytest

from app import clock, conditions, places, recommend
from tests.test_recommend import MILD, add, conn, names  # noqa: F401  (conn is a fixture)

HOME = (places.HOME_LAT, places.HOME_LON)
CENTRAL = (51.5136, -0.1365)     # central London, ~16 km from home
COLD = {'temperature_c': 3.0, 'humidity': 70.0, 'uv_index': 0.0, 'weather_time': '2026-11-16T07:00:00+00:00'}


@pytest.fixture
def weather(monkeypatch):
    def set_(w):
        monkeypatch.setattr(places, 'point_weather', lambda lat, lon, when: w)
    return set_


def test_haversine():
    assert places.km_between(*HOME, *HOME) == 0
    assert 15 < places.km_between(*HOME, *CENTRAL) < 17


def test_post_location_saves_distance_and_weather(client, weather):
    weather(COLD)
    r = client.post('/api/locations', json={'latitude': CENTRAL[0], 'longitude': CENTRAL[1], 'accuracy_m': 12})
    assert r.status_code == 200
    body = r.json()
    assert body['away'] and 15 < body['km_from_home'] < 17
    assert body['temperature_c'] == 3.0 and body['humidity_percent'] == 70.0
    assert body['message'].startswith('Saved: 16')
    listed = client.get('/api/locations').json()
    assert len(listed['locations']) == 1 and listed['exposure']['positions'] == 1


def test_numbers_as_text_and_missing_weather_filled_later(client, weather):
    # Shortcuts may send numbers as text; Open-Meteo may be unreachable on the first try
    r = client.post('/api/locations', json={'latitude': str(CENTRAL[0]), 'longitude': str(CENTRAL[1])})
    assert r.status_code == 200 and r.json()['temperature_c'] is None
    weather(COLD)
    client.post('/api/locations', json={'latitude': HOME[0], 'longitude': HOME[1]})
    temps = [l['temperature_c'] for l in client.get('/api/locations').json()['locations']]
    assert temps == [3.0, 3.0]


def test_bad_locations_rejected(client):
    assert client.post('/api/locations', json={'latitude': 95, 'longitude': 0}).status_code == 422
    assert client.post('/api/locations', json={'latitude': 51, 'longitude': 0, 'recorded_at': 'soon'}).status_code == 422
    future = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    assert client.post('/api/locations', json={'latitude': 51, 'longitude': 0, 'recorded_at': future}).status_code == 422
    assert client.post('/api/locations', json={'latitude': 51, 'longitude': 0},
                       headers={'X-API-Key': 'wrong'}).status_code == 401


def test_exposure_counts_time_out_between_positions():
    t0 = datetime(2026, 11, 16, 9, tzinfo=timezone.utc)
    pos = lambda h, km, t=None, rh=None, uv=None: {'recorded_at': clock.iso(t0 + timedelta(hours=h)), 'km_from_home': km,
                                                   'temperature_c': t, 'humidity_percent': rh, 'uv_index': uv}
    rows = [pos(0, 0.1), pos(1, 14, 4, 60, 1), pos(2, 14, 6, 40, 2), pos(5, 14, 7, 50, 1), pos(6, 0.2)]
    exp = places.exposure(rows, t0 + timedelta(hours=8))
    # out from 1 h: 1 h, then a 3 h gap capped at 2 h, then 1 h  = 4 h
    assert exp == {'positions': 3, 'hours_out': 4.0, 'max_km': 14, 'min_temperature_c': 4,
                   'min_humidity': 40, 'max_uv': 2}
    assert places.exposure([pos(0, 0.1)], t0) is None


def test_outside_is_where_the_phone_is(conn, weather):
    weather(COLD)
    now = clock.utcnow()
    places.add(conn, *CENTRAL, now - timedelta(minutes=30))
    where = conditions.place(conn)
    assert where['away'] and conditions.outdoor(conn, where)['where'] == '16 km from home'
    assert conditions.outdoor(conn, where)['temperature_c'] == 3.0
    # four hours later the position is stale: back to home weather (none logged here)
    later = now + timedelta(hours=4)
    assert conditions.place(conn, later)['away'] is False


def test_evening_after_cold_day_out_picks_rich_moisturiser(conn):
    add(conn, 'Oil-Free Gel', 'Moisturiser')
    add(conn, 'Barrier Cream', 'Moisturiser')
    day_out = {**MILD, 'exposure': {'hours_out': 5, 'min_temperature_c': 3, 'min_humidity': 70, 'max_uv': 1}}
    pm = recommend.recommend(conn, 'PM', day_out)
    assert names(pm) == ['Barrier Cream']
    assert 'out in the cold today' in pm['steps'][0]['reason']


def test_strong_sun_out_postpones_acids_and_retinoids(conn):
    add(conn, 'Glycolic Acid Toner', 'Toner')
    add(conn, 'Retinol 0.5%', 'Serum')
    add(conn, 'Niacinamide 10%', 'Serum')
    sunny = {**MILD, 'exposure': {'hours_out': 4, 'min_temperature_c': 24, 'min_humidity': 50, 'max_uv': 7}}
    pm = recommend.recommend(conn, 'PM', sunny)
    assert names(pm) == ['Niacinamide 10%']
    out = {o['bottle']['name']: o['reason'] for o in pm['left_out']}
    assert 'UV 7' in out['Glycolic Acid Toner'] and 'UV 7' in out['Retinol 0.5%']
    # the morning isn't affected
    assert 'Glycolic Acid Toner' not in {o['bottle']['name'] for o in recommend.recommend(conn, 'AM', sunny)['left_out']
                                         if 'UV' in o['reason']}
