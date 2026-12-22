"""Load cell: 1 Hz weight series and lift -> return usage events from the dock."""
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app import clock, power, routine
from app.auth import require_key
from app.db import mark_seen, transaction
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])

TAP_BEFORE_LIFT_S = 60   # a tap this long before the lift still identifies the bottle
REQUEST_TTL_S = 120      # an app zero/calibrate request not picked up by then is dropped (the pad may have changed)


class WeightSample(BaseModel):
    sample_id: str = Field(min_length=1, max_length=120)
    seq: int
    sampled_at: str | None = None
    raw: int
    grams: float | None = Field(default=None, ge=-5000, le=5000)
    time_quality: Literal['synced', 'uncertain'] = 'uncertain'


class WeightBatch(BaseModel):
    device_id: str = Field(min_length=1, max_length=100)
    samples: list[WeightSample] = Field(min_length=1, max_length=500)
    power: Literal['on', 'standby'] | None = None      # the mode the dock is in


class UsageIn(BaseModel):
    event_id: str = Field(min_length=1, max_length=120)
    device_id: str = Field(min_length=1, max_length=100)
    lifted_at: str | None = None
    returned_at: str | None = None
    off_s: float | None = None
    before_g: float
    after_g: float
    used_g: float


@router.post('/api/weights/batch')
def add_weights(b: WeightBatch, request: Request, conn=Depends(get_conn)):
    now = clock.iso(clock.utcnow())
    saved = 0
    with transaction(conn):
        for s in b.samples:
            quality = s.time_quality if s.sampled_at else 'uncertain'
            cur = conn.execute(
                'INSERT OR IGNORE INTO weights(device_id, sample_id, seq, sampled_at, received_at, time_quality, '
                'raw, grams) VALUES (?,?,?,?,?,?,?,?)',
                (b.device_id, s.sample_id, s.seq, s.sampled_at or now, now, quality, s.raw, s.grams))
            saved += cur.rowcount
        mark_seen(conn, b.device_id, now)
        power.note_dock(conn, b.device_id, b.power)
    routine.auto_apply(conn, request.app.state.settings)     # bottle back on the pad: product applied
    return {'saved': saved, 'duplicates': len(b.samples) - saved, 'command': _pending_request(conn, now),
            'power': power.desired(conn, request.app.state.settings)[0]}


# ---- Zero and calibration from the app ----
# The app stores a request; the dock gets it in the reply to its next weights upload (about every second),
# does it on the next steady readings, and posts the result to /api/scale/report. Until that report arrives
# the request is repeated in each reply; the dock ignores a request id it has already done.

class SpanIn(BaseModel):
    grams: float = Field(gt=0, le=5000)


class ScaleReport(BaseModel):
    kind: Literal['zero', 'span', 'auto_zero']
    ok: bool
    command_id: int | None = None
    device_id: str | None = Field(default=None, max_length=100)
    message: str | None = Field(default=None, max_length=200)
    offset: int | None = None
    counts_per_g: float | None = None
    shift_g: float | None = None
    at: str | None = None


def _pending_request(conn, now):
    with transaction(conn):
        row = conn.execute('SELECT id, kind, grams, requested_at FROM scale_log WHERE done_at IS NULL '
                           'AND requested_at IS NOT NULL ORDER BY id DESC LIMIT 1').fetchone()
        if row is None:
            return None
        if (clock.parse(now) - clock.parse(row['requested_at'])).total_seconds() > REQUEST_TTL_S:
            conn.execute("UPDATE scale_log SET done_at=?, ok=0, message='The dock did not pick it up in time' "
                         'WHERE id=?', (now, row['id']))
            return None
        conn.execute('UPDATE scale_log SET sent_at=COALESCE(sent_at, ?) WHERE id=?', (now, row['id']))
    return {'id': row['id'], 'kind': row['kind'], 'grams': row['grams']}


def _request(conn, kind, grams=None):
    now = clock.iso(clock.utcnow())
    with transaction(conn):
        conn.execute("UPDATE scale_log SET done_at=?, ok=0, message='Replaced by a newer request' "
                     'WHERE done_at IS NULL AND requested_at IS NOT NULL', (now,))
        cur = conn.execute('INSERT INTO scale_log(kind, grams, requested_at) VALUES (?,?,?)', (kind, grams, now))
    return {'id': cur.lastrowid, 'kind': kind, 'grams': grams, 'requested_at': now}


@router.post('/api/scale/zero')
def request_zero(conn=Depends(get_conn)):
    return _request(conn, 'zero')


@router.post('/api/scale/calibrate')
def request_span(b: SpanIn, conn=Depends(get_conn)):
    return _request(conn, 'span', b.grams)


@router.get('/api/scale/requests/{request_id}')
def get_request(request_id: int, conn=Depends(get_conn)):
    row = conn.execute('SELECT * FROM scale_log WHERE id=?', (request_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'No such request')
    return dict(row)


@router.get('/api/scale/log')
def scale_log(limit: int = Query(20, ge=1, le=500), conn=Depends(get_conn)):
    return [dict(r) for r in conn.execute('SELECT * FROM scale_log ORDER BY id DESC LIMIT ?', (limit,))]


@router.post('/api/scale/report')
def scale_report(r: ScaleReport, conn=Depends(get_conn)):
    now = clock.iso(clock.utcnow())
    values = (r.at or now, int(r.ok), r.message, r.device_id, r.offset, r.counts_per_g, r.shift_g)
    with transaction(conn):
        updated = 0
        if r.command_id is not None:
            updated = conn.execute(
                'UPDATE scale_log SET done_at=?, ok=?, message=?, device_id=?, raw_offset=?, counts_per_g=?, '
                'shift_g=? WHERE id=? AND (done_at IS NULL OR ok=0)', values + (r.command_id,)).rowcount
        if not updated and r.command_id is None:
            conn.execute('INSERT INTO scale_log(kind, done_at, ok, message, device_id, raw_offset, counts_per_g, '
                         'shift_g) VALUES (?,?,?,?,?,?,?,?)', (r.kind,) + values)
    return {'saved': True}


@router.post('/api/usage')
def add_usage(u: UsageIn, conn=Depends(get_conn)):
    now = clock.iso(clock.utcnow())
    quality = 'synced' if u.lifted_at and u.returned_at else 'uncertain'
    with transaction(conn):
        cur = conn.execute(
            'INSERT OR IGNORE INTO usage_events(event_id, device_id, lifted_at, returned_at, off_s, before_g, '
            'after_g, used_g, time_quality, received_at) VALUES (?,?,?,?,?,?,?,?,?,?)',
            (u.event_id, u.device_id, u.lifted_at or now, u.returned_at or now, u.off_s, u.before_g, u.after_g,
             u.used_g, quality, now))
    return {'saved': cur.rowcount == 1, 'duplicate': cur.rowcount == 0}


@router.get('/api/weights/latest')
def latest_weight(conn=Depends(get_conn)):
    row = conn.execute('SELECT device_id, sampled_at, received_at, raw, grams FROM weights '
                       'ORDER BY id DESC LIMIT 1').fetchone()
    if row is None:
        return {'weight': None}
    age_s = (clock.utcnow() - clock.parse(row['received_at'])).total_seconds()
    return {'weight': dict(row), 'age_s': round(age_s, 1)}


# The bottle is the one whose tag was tapped closest before it went back on the scale
# (from 60 s before the lift until the return). Worked out on read, so late taps still count.
USAGE_SQL = f'''
SELECT u.*, (
    SELECT e.bottle_id FROM events e
    WHERE e.type LIKE 'nfc_%' AND e.bottle_id IS NOT NULL
      AND julianday(COALESCE(e.event_time, e.received_at))
          BETWEEN julianday(u.lifted_at) - {TAP_BEFORE_LIFT_S} / 86400.0 AND julianday(u.returned_at)
    ORDER BY julianday(COALESCE(e.event_time, e.received_at)) DESC LIMIT 1) AS bottle_id
FROM usage_events u ORDER BY u.returned_at DESC LIMIT ?
'''


@router.get('/api/usage')
def list_usage(limit: int = Query(20, ge=1, le=500), conn=Depends(get_conn)):
    out = []
    for row in conn.execute(USAGE_SQL, (limit,)).fetchall():
        item = dict(row)
        product = None
        if item['bottle_id'] is not None:
            p = conn.execute('SELECT p.name, p.brand FROM bottles b JOIN products p ON p.id=b.product_id '
                             'WHERE b.id=?', (item['bottle_id'],)).fetchone()
            product = dict(p) if p else None
        item['product'] = product
        out.append(item)
    return out
