"""Phone positions from the iPhone Shortcuts automation (see docs/LOCATION_SETUP.md)."""
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app import clock, places
from app.auth import require_key
from app.db import transaction
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])


class LocationIn(BaseModel):
    latitude: float = Field(ge=-90, le=90)
    longitude: float = Field(ge=-180, le=180)
    accuracy_m: float | None = Field(default=None, ge=0)
    recorded_at: str | None = None   # ISO 8601; the time it arrived if missing
    source: str = Field(default='shortcuts', max_length=40)


def _when(text: str | None) -> datetime:
    now = clock.utcnow()
    if not text:
        return now
    try:
        t = datetime.fromisoformat(text.strip().replace('Z', '+00:00'))
    except ValueError:
        raise HTTPException(422, 'recorded_at must be an ISO 8601 date and time')
    t = t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    if t > now + timedelta(minutes=10):
        raise HTTPException(422, 'recorded_at is in the future')
    return t.astimezone(timezone.utc)


@router.post('/api/locations')
def add_location(loc: LocationIn, conn=Depends(get_conn)):
    when = _when(loc.recorded_at)
    with transaction(conn):
        saved = places.add(conn, loc.latitude, loc.longitude, when, loc.accuracy_m, loc.source)
        places.fill_missing(conn)
    away = (saved['km_from_home'] or 0) > places.AWAY_KM
    weather = (f"{saved['temperature_c']:.0f} °C, {saved['humidity_percent']:.0f} % RH, UV {saved['uv_index'] or 0:.0f}"
               if saved['temperature_c'] is not None else 'weather not available yet')
    return {**saved, 'away': away,
            'message': f"Saved: {saved['km_from_home']:.1f} km from home, {weather}"}


@router.get('/api/locations')
def list_locations(hours: float = 24, conn=Depends(get_conn)):
    now = clock.utcnow()
    rows = places.between(conn, now - timedelta(hours=hours), now + timedelta(minutes=1))
    return {'locations': rows, 'exposure': places.exposure(rows, now)}
