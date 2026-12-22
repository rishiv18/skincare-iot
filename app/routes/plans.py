from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import clock, plans, power
from app.auth import require_key
from app.catalogue import bottle_view
from app.db import transaction, write_plan_version
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])
Routine = Literal['AM', 'PM']


class StepIn(BaseModel):
    bottle_id: int
    required: bool = True
    days: str = Field(default='1111111', pattern=r'^[01]{7}$')
    timer_seconds: int | None = Field(default=None, ge=1, le=3600)


class PlanIn(BaseModel):
    steps: list[StepIn] = Field(max_length=20)


@router.get('/api/routines/{routine}')
def get_plan(routine: Routine, conn=Depends(get_conn)):
    return {**plans.plan_view(conn, routine), 'mode': plans.routine_mode(conn, routine)}


@router.put('/api/routines/{routine}')
def put_plan(routine: Routine, plan: PlanIn, conn=Depends(get_conn)):
    ids = [s.bottle_id for s in plan.steps]
    if len(ids) != len(set(ids)):
        raise HTTPException(422, 'A bottle can only appear once in a routine')
    with transaction(conn):
        for bid in ids:
            b = bottle_view(conn, bid)
            if not b or b['status'] != 'active':
                raise HTTPException(422, f'Bottle {bid} does not exist or is not active')
        conn.execute('DELETE FROM routine_steps WHERE routine=?', (routine,))
        for position, s in enumerate(plan.steps):
            conn.execute('INSERT INTO routine_steps(routine, position, bottle_id, required, days, timer_seconds) '
                         'VALUES (?,?,?,?,?,?)', (routine, position, s.bottle_id, int(s.required), s.days,
                                                  s.timer_seconds))
        write_plan_version(conn, routine, clock.iso(clock.utcnow()))
        plans.set_mode(conn, routine, 'manual')          # saving your own plan means you want to use it
    return plans.plan_view(conn, routine)


@router.get('/api/today')
def today(request: Request, conn=Depends(get_conn)):
    """Today's morning and evening routines: chosen automatically (with reasons) or from the saved plan."""
    day = plans.local_today(request.app.state.settings)
    power.note_app(conn)                      # opening the app wakes the dock (within ~30 s)
    out = {'local_date': day.isoformat()}
    for routine in ('AM', 'PM'):
        p = plans.planned(conn, routine, day)
        out['conditions'] = p['conditions']
        out[routine] = [{**s, 'required': bool(s['required'])} for s in p['steps']]
        out[f'{routine}_mode'] = p['mode']
        out[f'{routine}_left_out'] = p['left_out']
    out['history'] = plans.history(conn, day)
    return out


class ModeIn(BaseModel):
    mode: Literal['auto', 'manual']


@router.put('/api/routines/{routine}/mode')
def put_mode(routine: Routine, body: ModeIn, conn=Depends(get_conn)):
    with transaction(conn):
        plans.set_mode(conn, routine, body.mode)
    return {'routine': routine, 'mode': body.mode}
