from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request

from app import clock, routine
from app.auth import require_key
from app.db import transaction
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])

CUE_TTL_S = 5        # dock clears the light if no poll succeeds within this time
WRONG_FLASH_S = 3    # how long a wrong/unknown tap shows on the dock
DONE_SHOW_S = 5      # how long the "routine finished" cue shows


def _age_s(iso: str) -> float:
    return (clock.utcnow() - clock.parse(iso)).total_seconds()


def build_cue(conn, settings) -> dict:
    cue = _cue(conn, settings)
    cue['cue_key'] = f"{cue['state']}:{cue['led_position']}:{cue['session_id']}:{cue['revision']}"
    return cue


def _cue(conn, settings) -> dict:
    """What the dock should show now.

    Dock contract: apply the cue whenever `cue_key` differs from the last one applied (the state can change
    without a revision bump, e.g. when a wrong-tap flash ends). Every successful poll resets the expiry;
    clear the light only if no poll has succeeded for `expires_in_s` seconds.
    """
    base = {'revision': 0, 'session_id': None, 'step_id': None, 'state': 'idle', 'led_position': None,
            'expires_in_s': CUE_TTL_S, 'server_time': clock.iso(clock.utcnow())}
    state = routine.session_state(conn, settings)
    if state is None:
        last = routine.latest_session(conn)
        if last and last['outcome'] in ('complete', 'partial') and last['ended_at'] \
                and _age_s(last['ended_at']) <= DONE_SHOW_S:
            return {**base, 'state': 'done', 'revision': last['revision'], 'session_id': last['id']}
        return base
    current = state['current']
    cue_state = 'selected' if current['status'] == 'selected' else 'guide'
    tap = state['last_tap']
    if tap and tap['result'] in ('wrong', 'unknown') and _age_s(tap['at']) <= WRONG_FLASH_S:
        cue_state = 'wrong'
    return {**base, 'revision': state['revision'], 'session_id': state['session_id'],
            'step_id': current['step_id'], 'state': cue_state, 'led_position': current['bottle']['led_position']}


@router.get('/api/dock/cue')
def dock_cue(request: Request, device_id: str = Query(min_length=1, max_length=100), conn=Depends(get_conn)):
    settings = request.app.state.settings
    routine.expire_stale(conn, settings)
    cue = build_cue(conn, settings)
    with transaction(conn):
        conn.execute('INSERT INTO devices(device_id, last_seen, last_cue_revision) VALUES (?,?,?) '
                     'ON CONFLICT(device_id) DO UPDATE SET last_seen=excluded.last_seen, '
                     'last_cue_revision=excluded.last_cue_revision',
                     (device_id, clock.iso(clock.utcnow()), cue['revision']))
    return cue
