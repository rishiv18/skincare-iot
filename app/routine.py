"""All routine state transitions. Routes parse input and call these; nothing else writes sessions."""
import json
import uuid
from datetime import timedelta

from app import clock, plans
from app.catalogue import bottle_view, resolve_tag
from app.config import Settings
from app.db import transaction


class Conflict(Exception):
    """The request no longer matches the session's current state (HTTP 409)."""


class NotFound(Exception):
    pass


class NothingDue(Exception):
    pass


TAP_RESULTS = {'nfc_select': 'match', 'nfc_wrong': 'wrong'}


def _now() -> str:
    return clock.iso(clock.utcnow())


def _in_progress(conn):
    return conn.execute("SELECT * FROM sessions WHERE outcome='in_progress' ORDER BY started_at DESC LIMIT 1").fetchone()


def _step_rows(conn, session_id):
    return conn.execute('SELECT * FROM session_steps WHERE session_id=? ORDER BY position', (session_id,)).fetchall()


def _last_tap(conn, session_id):
    e = conn.execute("SELECT * FROM events WHERE session_id=? AND accepted=1 AND type IN ('nfc_select','nfc_wrong') "
                     "ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
    if not e:
        return None
    result = 'unknown' if e['reason'] == 'unknown_tag' else TAP_RESULTS[e['type']]
    return {'result': result, 'at': e['received_at'],
            'bottle': bottle_view(conn, e['bottle_id']) if e['bottle_id'] else None}


def state_of(conn, session) -> dict:
    steps = _step_rows(conn, session['id'])
    names = {}
    for s in steps:
        names[s['bottle_id']] = names.get(s['bottle_id']) or bottle_view(conn, s['bottle_id'])
    current = None
    if session['outcome'] == 'in_progress' and session['current_index'] < len(steps):
        s = steps[session['current_index']]
        current = {'step_id': s['id'], 'position': s['position'], 'required': bool(s['required']),
                   'timer_seconds': s['timer_seconds'], 'status': s['status'], 'started_at': s['started_at'],
                   'selected': s['selected_at'] is not None, 'bottle': names[s['bottle_id']]}
    return {
        'session_id': session['id'], 'routine': session['routine'], 'outcome': session['outcome'],
        'revision': session['revision'], 'index': session['current_index'], 'total': len(steps),
        'started_at': session['started_at'], 'ended_at': session['ended_at'],
        'current': current, 'last_tap': _last_tap(conn, session['id']),
        'steps': [{'step_id': s['id'], 'position': s['position'], 'name': names[s['bottle_id']]['name'],
                   'status': s['status'], 'required': bool(s['required'])} for s in steps],
    }


def session_state(conn, settings: Settings) -> dict | None:
    session = _in_progress(conn)
    return state_of(conn, session) if session else None


def latest_session(conn):
    return conn.execute('SELECT * FROM sessions ORDER BY started_at DESC LIMIT 1').fetchone()


def expire_stale(conn, settings: Settings) -> None:
    cutoff = clock.iso(clock.utcnow() - timedelta(seconds=settings.abandon_after_s))
    with transaction(conn):
        for s in conn.execute("SELECT id FROM sessions WHERE outcome='in_progress' AND started_at < ?",
                              (cutoff,)).fetchall():
            _end(conn, s['id'], 'abandoned')
            _record(conn, f"auto-abandon-{s['id']}", 'end', session_id=s['id'], reason='timeout')


def dock_online(conn, settings: Settings) -> bool:
    cutoff = clock.iso(clock.utcnow() - timedelta(seconds=settings.dock_offline_s))
    return conn.execute('SELECT 1 FROM devices WHERE last_seen >= ?', (cutoff,)).fetchone() is not None


def _record(conn, event_id, type_, *, accepted=1, response=None, **fields) -> None:
    cols = ['event_id', 'type', 'received_at', 'accepted', 'response', *fields]
    values = [event_id, type_, _now(), accepted, json.dumps(response) if response is not None else None,
              *fields.values()]
    conn.execute(f"INSERT INTO events({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})", values)


def _replay(conn, event_id):
    row = conn.execute('SELECT response FROM events WHERE event_id=?', (event_id,)).fetchone()
    if row is None:
        return None
    return json.loads(row['response']) if row['response'] else {}


def _store_response(conn, event_id, response) -> None:
    conn.execute('UPDATE events SET response=? WHERE event_id=?', (json.dumps(response), event_id))


def _end(conn, session_id, outcome) -> None:
    conn.execute('UPDATE sessions SET outcome=?, ended_at=?, revision=revision+1 WHERE id=?',
                 (outcome, _now(), session_id))


def start(conn, settings: Settings, routine: str, event_id: str) -> tuple[dict, bool]:
    """Returns (state, created). An in-progress session is returned instead of starting another."""
    expire_stale(conn, settings)
    with transaction(conn):
        replay = _replay(conn, event_id)
        if replay is not None:
            return replay, False
        existing = _in_progress(conn)
        if existing:
            return state_of(conn, existing), False
        today = plans.local_today(settings)
        steps = plans.due_steps(conn, routine, today)
        if not steps:
            raise NothingDue('Nothing is scheduled for this routine today')
        sid, now = uuid.uuid4().hex, _now()
        conn.execute('INSERT INTO sessions(id, routine, local_date, started_at, plan_snapshot) VALUES (?,?,?,?,?)',
                     (sid, routine, today.isoformat(), now, json.dumps(steps)))
        for i, s in enumerate(steps):
            conn.execute('INSERT INTO session_steps(session_id, position, routine_step_id, bottle_id, required, '
                         'timer_seconds, started_at) VALUES (?,?,?,?,?,?,?)',
                         (sid, i, s['routine_step_id'], s['bottle_id'], s['required'], s['timer_seconds'],
                          now if i == 0 else None))
        state = state_of(conn, conn.execute('SELECT * FROM sessions WHERE id=?', (sid,)).fetchone())
        _record(conn, event_id, 'start', session_id=sid, revision=1, response=state)
        return state, True


def resolve_step(conn, settings: Settings, session_id: str, step_id: int, action: str,
                 event_id: str, revision: int) -> dict:
    """Complete or skip the current step. Raises NotFound / Conflict(state)."""
    expire_stale(conn, settings)
    with transaction(conn):
        replay = _replay(conn, event_id)
        if replay is not None:
            return replay
        session = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
        if not session:
            raise NotFound('Session not found')
        steps = _step_rows(conn, session_id)
        current = steps[session['current_index']] if session['current_index'] < len(steps) else None
        # step_id alone guards against double presses and a second phone: once a step is resolved it is
        # no longer current. The revision is not compared, because NFC taps also bump it and a user who
        # taps then presses Done within one poll would otherwise be rejected.
        if session['outcome'] != 'in_progress' or current is None or current['id'] != step_id:
            raise Conflict(state_of(conn, session))
        now = _now()
        conn.execute('UPDATE session_steps SET status=?, resolved_at=? WHERE id=?',
                     ('completed' if action == 'complete' else 'skipped', now, step_id))
        nxt = session['current_index'] + 1
        conn.execute('UPDATE sessions SET current_index=?, revision=revision+1 WHERE id=?', (nxt, session_id))
        if nxt < len(steps):
            conn.execute('UPDATE session_steps SET started_at=? WHERE id=?', (now, steps[nxt]['id']))
        else:
            done = all(s['status'] == 'completed' or (s['id'] == step_id and action == 'complete')
                       for s in steps if s['required'])
            _end(conn, session_id, 'complete' if done else 'partial')
        _record(conn, event_id, action, session_id=session_id, step_id=step_id, bottle_id=current['bottle_id'],
                revision=revision)
        state = state_of(conn, conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone())
        _store_response(conn, event_id, state)
        return state


def abandon(conn, settings: Settings, session_id: str, event_id: str) -> dict:
    with transaction(conn):
        replay = _replay(conn, event_id)
        if replay is not None:
            return replay
        session = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
        if not session:
            raise NotFound('Session not found')
        if session['outcome'] == 'in_progress':
            _end(conn, session_id, 'abandoned')
        state = state_of(conn, conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone())
        _record(conn, event_id, 'end', session_id=session_id, reason='user', response=state)
        return state


def apply_tap(conn, settings: Settings, *, event_id: str, device_id: str, uid: str, session_id=None,
              step_id=None, revision=None, event_time=None) -> dict:
    """Record an NFC tap. A tap only ever selects; it never resolves or advances a step."""
    expire_stale(conn, settings)
    with transaction(conn):
        replay = _replay(conn, event_id)
        if replay is not None:
            return {**replay, 'duplicate': True}
        bottle = resolve_tag(conn, uid)
        bottle = dict(bottle) if bottle else None
        bottle_id = bottle['bottle_id'] if bottle else None
        common = dict(device_id=device_id, tag_uid=uid, bottle_id=bottle_id, event_time=event_time,
                      revision=revision)
        session = _in_progress(conn)
        if not session:
            result, type_, extra = 'idle', 'nfc_idle', {}
        else:
            steps = _step_rows(conn, session['id'])
            current = steps[session['current_index']]
            if session_id is not None and session_id != session['id']:
                result, type_, extra = 'stale', 'nfc_late', {'accepted': 0, 'reason': 'other_session'}
            elif step_id is not None and step_id != current['id']:
                result, type_, extra = 'stale', 'nfc_late', {'accepted': 0, 'reason': 'stale_step'}
            elif bottle_id is not None and bottle_id == current['bottle_id']:
                result, type_, extra = 'match', 'nfc_select', {}
                conn.execute("UPDATE session_steps SET status='selected', selected_at=COALESCE(selected_at, ?) "
                             "WHERE id=?", (_now(), current['id']))
            elif bottle_id is None:
                result, type_, extra = 'unknown', 'nfc_wrong', {'reason': 'unknown_tag'}
            else:
                result, type_, extra = 'wrong', 'nfc_wrong', {}
            if result != 'stale':
                conn.execute('UPDATE sessions SET revision=revision+1 WHERE id=?', (session['id'],))
            if result == 'stale':  # keep what the device believed, for debugging
                extra.update(session_id=session_id or session['id'], step_id=step_id)
            else:
                extra.update(session_id=session['id'], step_id=current['id'])
        _record(conn, event_id, type_, **common, **extra)
        if session:
            session = conn.execute('SELECT * FROM sessions WHERE id=?', (session['id'],)).fetchone()
        response = {'saved': True, 'duplicate': False, 'result': result, 'bottle': bottle,
                    'session': state_of(conn, session) if session else None}
        _store_response(conn, event_id, response)
        return response


def latest_tap(conn) -> dict | None:
    e = conn.execute("SELECT * FROM events WHERE type LIKE 'nfc_%' ORDER BY id DESC LIMIT 1").fetchone()
    if not e:
        return None
    return {'tag_uid': e['tag_uid'], 'at': e['received_at'],
            'bottle': bottle_view(conn, e['bottle_id']) if e['bottle_id'] else None}
