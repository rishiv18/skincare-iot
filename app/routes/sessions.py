import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from app import power, routine
from app.auth import require_key
from app.db import normalize_uid
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])
EventId = Field(min_length=1, max_length=120)


class StartIn(BaseModel):
    routine: Literal['AM', 'PM']
    event_id: str = EventId


class ActionIn(BaseModel):
    event_id: str = EventId
    revision: int


class AbandonIn(BaseModel):
    event_id: str = EventId


class ScanIn(BaseModel):
    uid: str
    device_id: str = Field(min_length=1, max_length=100)
    event_id: str = EventId
    session_id: str | None = Field(default=None, max_length=64)
    step_id: int | None = None
    revision: int | None = None
    event_time: str | None = Field(default=None, max_length=40)


def settings(request: Request):
    return request.app.state.settings


@router.post('/api/sessions')
def start_session(body: StartIn, request: Request, conn=Depends(get_conn)):
    try:
        state, created = routine.start(conn, settings(request), body.routine, body.event_id)
    except routine.NothingDue as e:
        raise HTTPException(422, str(e))
    return JSONResponse({'session': state}, status_code=201 if created else 200)


@router.get('/api/sessions/current')
def current_session(request: Request, conn=Depends(get_conn)):
    routine.expire_stale(conn, settings(request))
    routine.auto_apply(conn, settings(request))
    power.note_app(conn)                      # the app is open: keep the dock awake
    return {'session': routine.session_state(conn, settings(request)),
            'dock_online': routine.dock_online(conn, settings(request)),
            'dock_power': power.status(conn, settings(request))}


@router.get('/api/sessions/{session_id}')
def get_session(session_id: str, request: Request, conn=Depends(get_conn)):
    """A routine's state, also after it ended (the phone shows the summary from it)."""
    row = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
    if row is None:
        raise HTTPException(404, 'No such routine')
    return {'session': routine.state_of(conn, row, settings(request))}


class PowerIn(BaseModel):
    setting: Literal['auto', 'on', 'standby']


@router.get('/api/dock/power')
def get_power(request: Request, conn=Depends(get_conn)):
    return power.status(conn, settings(request))


@router.put('/api/dock/power')
def put_power(body: PowerIn, request: Request, conn=Depends(get_conn)):
    power.set_setting(conn, body.setting)
    return power.status(conn, settings(request))


@router.post('/api/sessions/{session_id}/steps/{step_id}/apply')
def apply_step(session_id: str, step_id: int, body: AbandonIn, request: Request, conn=Depends(get_conn)):
    """The current product has been applied: records the grams and starts its wait timer."""
    try:
        return {'session': routine.apply(conn, settings(request), session_id, step_id, body.event_id)}
    except routine.NotFound as e:
        raise HTTPException(404, str(e))
    except routine.Conflict as e:
        return JSONResponse({'detail': 'This step has already changed', 'session': e.args[0]}, status_code=409)


class CoverageIn(BaseModel):
    event_id: str = EventId
    tracked: bool
    started_at: str | None = Field(default=None, max_length=40)
    touches: list[int] | None = Field(default=None, max_length=5000)
    report: dict | None = None
    method: dict | None = None


@router.post('/api/sessions/{session_id}/steps/{step_id}/coverage')
def step_coverage(session_id: str, step_id: int, body: CoverageIn, request: Request, conn=Depends(get_conn)):
    """The Apply camera is done: stores where the hands went, linked to this step, and starts the absorb wait."""
    if body.touches is not None and any(t < 0 or t > 65535 for t in body.touches):
        raise HTTPException(422, 'touches must be 0-65535')
    if len(json.dumps(body.report or {})) > 20000 or len(json.dumps(body.method or {})) > 4000:
        raise HTTPException(422, 'report or method too large')
    try:
        return {'session': routine.record_coverage(conn, settings(request), session_id, step_id, body.model_dump())}
    except routine.NotFound as e:
        raise HTTPException(404, str(e))
    except ValueError as e:
        raise HTTPException(422, str(e))
    except routine.Conflict as e:
        return JSONResponse({'detail': 'This step has already changed', 'session': e.args[0]}, status_code=409)


class ClientLogIn(BaseModel):
    message: str = Field(max_length=500)
    page: str | None = Field(default=None, max_length=40)
    agent: str | None = Field(default=None, max_length=200)


@router.post('/api/client-log')
def client_log(body: ClientLogIn, request: Request):
    """Errors from the phone app (camera, tracking), appended to client.log next to the database."""
    from pathlib import Path
    from app import clock
    path = Path(settings(request).db_path).parent / 'client.log'
    if path.exists() and path.stat().st_size > 1_000_000:
        path.replace(path.with_suffix('.log.1'))
    line = f"{clock.iso(clock.utcnow())}  [{body.page}]  {body.message}  ({body.agent})"
    with open(path, 'a', encoding='utf-8') as f:
        f.write(line.replace('\n', ' ') + '\n')
    return {'ok': True}


@router.post('/api/sessions/{session_id}/steps/{step_id}/{action}')
def resolve_step(session_id: str, step_id: int, action: Literal['complete', 'skip'], body: ActionIn,
                 request: Request, conn=Depends(get_conn)):
    try:
        state = routine.resolve_step(conn, settings(request), session_id, step_id, action, body.event_id,
                                     body.revision)
    except routine.NotFound as e:
        raise HTTPException(404, str(e))
    except routine.Conflict as e:
        return JSONResponse({'detail': 'This step has already changed', 'session': e.args[0]}, status_code=409)
    return {'session': state}


class FeedbackIn(BaseModel):
    skin_feel: int | None = Field(default=None, ge=1, le=5)
    confidence: int | None = Field(default=None, ge=1, le=5)
    note: str | None = Field(default=None, max_length=500)


@router.post('/api/sessions/{session_id}/feedback')
def session_feedback(session_id: str, body: FeedbackIn, conn=Depends(get_conn)):
    try:
        return {'session': routine.feedback(conn, session_id, body.skin_feel, body.confidence, body.note)}
    except routine.NotFound as e:
        raise HTTPException(404, str(e))


@router.post('/api/sessions/{session_id}/abandon')
def abandon_session(session_id: str, body: AbandonIn, request: Request, conn=Depends(get_conn)):
    try:
        return {'session': routine.abandon(conn, settings(request), session_id, body.event_id)}
    except routine.NotFound as e:
        raise HTTPException(404, str(e))


@router.post('/api/scans')
def add_scan(body: ScanIn, request: Request, conn=Depends(get_conn)):
    try:
        uid = normalize_uid(body.uid)
    except ValueError:
        raise HTTPException(422, 'Invalid tag UID')
    return routine.apply_tap(conn, settings(request), event_id=body.event_id, device_id=body.device_id, uid=uid,
                             session_id=body.session_id, step_id=body.step_id, revision=body.revision,
                             event_time=body.event_time)


@router.get('/api/scans/latest')
def latest_scan(conn=Depends(get_conn)):
    return routine.latest_tap(conn)
