from typing import Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field

from app import clock, power
from app.auth import require_key
from app.db import transaction, mark_seen
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])

Temperature = Field(ge=-45, le=130)
Humidity = Field(ge=0, le=100)


class Reading(BaseModel):
    device_id: str = Field(min_length=1, max_length=100)
    temperature: float = Temperature
    humidity: float = Humidity


class Sample(BaseModel):
    sample_id: str = Field(min_length=1, max_length=120)
    seq: int
    sampled_at: str | None = None
    temperature: float = Temperature
    humidity: float = Humidity
    time_quality: Literal['synced', 'uncertain'] = 'uncertain'


class Batch(BaseModel):
    device_id: str = Field(min_length=1, max_length=100)
    samples: list[Sample] = Field(min_length=1, max_length=500)
    power: Literal['on', 'standby'] | None = None      # the mode the dock is in


INSERT = ('INSERT OR IGNORE INTO readings(timestamp, device_id, temperature, humidity, sample_id, seq, '
          'sampled_at, received_at, time_quality) VALUES (?,?,?,?,?,?,?,?,?)')


@router.post('/readings')
def add_reading(r: Reading, conn=Depends(get_conn)):
    now = clock.iso(clock.utcnow())
    with transaction(conn):
        conn.execute(INSERT, (now, r.device_id, r.temperature, r.humidity, None, None, now, now, 'server'))
    return {'saved': True, 'timestamp': now}


@router.post('/api/readings/batch')
def add_batch(b: Batch, request: Request, conn=Depends(get_conn)):
    now = clock.iso(clock.utcnow())
    saved = 0
    with transaction(conn):
        for s in b.samples:
            quality = s.time_quality if s.sampled_at else 'uncertain'
            cur = conn.execute(INSERT, (now, b.device_id, s.temperature, s.humidity, s.sample_id, s.seq,
                                        s.sampled_at or now, now, quality))
            saved += cur.rowcount
        mark_seen(conn, b.device_id, now)
        power.note_dock(conn, b.device_id, b.power)
    # the dock's power mode travels back in the reply (every 30 s even in standby)
    return {'saved': saved, 'duplicates': len(b.samples) - saved,
            'power': power.desired(conn, request.app.state.settings)[0]}
