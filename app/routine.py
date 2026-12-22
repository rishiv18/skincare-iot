"""All routine state transitions. Routes parse input and call these; nothing else writes sessions."""
import json
import uuid
from datetime import timedelta

from app import adherence, care, clock, conditions, coverage_data, plans, recommend, station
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


def step_tag(conn, step) -> dict:
    """This step's NFC check: does its bottle have a tag, and what did the reader last see during the step.
    result: 'match' (its own tag), 'wrong' (another bottle's: bottle says which), 'unknown' (an unpaired tag)
    or None (nothing read yet). matched_at: when its own tag was first read."""
    paired = conn.execute('SELECT 1 FROM tag_pairings WHERE bottle_id=? AND unpaired_at IS NULL',
                          (step['bottle_id'],)).fetchone() is not None
    taps = conn.execute("SELECT * FROM events WHERE step_id=? AND accepted=1 AND type IN ('nfc_select','nfc_wrong') "
                        'ORDER BY id', (step['id'],)).fetchall()
    first = next((e for e in taps if e['type'] == 'nfc_select'), None)
    last = taps[-1] if taps else None
    result = None if not last else 'unknown' if last['reason'] == 'unknown_tag' else TAP_RESULTS[last['type']]
    return {'paired': paired, 'result': result, 'matched_at': first['received_at'] if first else None,
            'bottle': bottle_view(conn, last['bottle_id']) if result == 'wrong' and last['bottle_id'] else None}


def step_live(conn, step, tag=None) -> dict:
    """The weigh-station reading for this step (see station.live)."""
    if not step['started_at']:
        return {}
    tag = tag or step_tag(conn, step)
    return station.live(conn, step['started_at'], first=step['position'] == 0, tagged=tag['matched_at'] is not None)


def _json(text):
    return json.loads(text) if text else None


def _coverage_state(conn, step, bottle, settings) -> dict:
    """Whether this step has an Apply camera stage, and whether it's been done."""
    kind = coverage_data.product_type(bottle) if settings is not None and settings.coverage_step else None
    done = conn.execute('SELECT 1 FROM step_coverage WHERE step_id=?', (step['id'],)).fetchone() is not None
    return {'needed': kind is not None, 'done': done, 'product_type': kind}


def state_of(conn, session, settings=None) -> dict:
    steps = _step_rows(conn, session['id'])
    names = {}
    for s in steps:
        names[s['bottle_id']] = names.get(s['bottle_id']) or bottle_view(conn, s['bottle_id'])
    current = None
    if session['outcome'] == 'in_progress' and session['current_index'] < len(steps):
        s = steps[session['current_index']]
        tag = step_tag(conn, s)
        current = {'step_id': s['id'], 'position': s['position'], 'required': bool(s['required']),
                   'timer_seconds': s['timer_seconds'], 'status': s['status'], 'started_at': s['started_at'],
                   'selected': s['selected_at'] is not None, 'bottle': names[s['bottle_id']],
                   'target_g': s['target_g'], 'reason': s['reason'], 'applied_at': s['applied_at'],
                   'application': care.application(names[s['bottle_id']]),
                   'skin': recommend.skin_state(names[s['bottle_id']]),
                   'wait_until': s['wait_until'], 'used_g': s['used_g'], 'auto_applied': bool(s['auto_applied']),
                   # live weigh-station reading until the product is applied
                   'live': step_live(conn, s, tag) if s['started_at'] and not s['applied_at'] else None,
                   # NFC: the bottle on the pad is this step's (a dose only counts by itself once it is)
                   'tag': tag,
                   # Apply camera stage (after dispensing, before the absorb wait)
                   'coverage': _coverage_state(conn, s, names[s['bottle_id']], settings)}
    return {
        'session_id': session['id'], 'routine': session['routine'], 'outcome': session['outcome'],
        'revision': session['revision'], 'index': session['current_index'], 'total': len(steps),
        'started_at': session['started_at'], 'ended_at': session['ended_at'],
        'current': current, 'last_tap': _last_tap(conn, session['id']),
        'context': _json(session['context']), 'adherence': _json(session['adherence']),
        'feedback': {'skin_feel': session['skin_feel'], 'confidence': session['confidence'],
                     'note': session['feedback_note']} if session['feedback_at'] else None,
        'steps': [{'step_id': s['id'], 'position': s['position'], 'name': names[s['bottle_id']]['name'],
                   'status': s['status'], 'required': bool(s['required']), 'target_g': s['target_g'],
                   'used_g': s['used_g'], 'timer_seconds': s['timer_seconds'],
                   'wait_skipped': bool(s['wait_skipped']),
                   'rinse_off': care.application(names[s['bottle_id']])['kind'] == 'rinse_off',
                   'skin': recommend.skin_state(names[s['bottle_id']])['state']} for s in steps],
    }


def session_state(conn, settings: Settings) -> dict | None:
    session = _in_progress(conn)
    return state_of(conn, session, settings) if session else None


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
    from app import power
    return power.online(conn, settings)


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
    steps = [dict(r) for r in _step_rows(conn, session_id)]
    taps = {r['type']: r['n'] for r in conn.execute(
        "SELECT type, COUNT(*) AS n FROM events WHERE session_id=? AND accepted=1 AND type IN ('nfc_select','nfc_wrong') "
        'GROUP BY type', (session_id,))}
    score = adherence.score(steps, taps.get('nfc_select', 0), taps.get('nfc_wrong', 0))
    score['weigh_station_method'] = station.METHOD
    conn.execute('UPDATE sessions SET outcome=?, ended_at=?, revision=revision+1, adherence=? WHERE id=?',
                 (outcome, _now(), json.dumps(score), session_id))


def start(conn, settings: Settings, routine: str, event_id: str) -> tuple[dict, bool]:
    """Returns (state, created). An in-progress session is returned instead of starting another."""
    expire_stale(conn, settings)
    with transaction(conn):
        replay = _replay(conn, event_id)
        if replay is not None:
            return replay, False
        existing = _in_progress(conn)
        if existing:
            return state_of(conn, existing, settings), False
        today = plans.local_today(settings)
        planned = plans.planned(conn, routine, today)
        steps = planned['steps']
        if not steps:
            raise NothingDue('Nothing is scheduled for this routine today')
        sid, now = uuid.uuid4().hex, _now()
        snapshot = [{k: v for k, v in st.items() if k != 'bottle'} for st in steps]
        conn.execute('INSERT INTO sessions(id, routine, local_date, started_at, plan_snapshot, context) '
                     'VALUES (?,?,?,?,?,?)', (sid, routine, today.isoformat(), now, json.dumps(snapshot),
                                              json.dumps({'mode': planned['mode'], 'conditions': planned['conditions']})))
        for i, st in enumerate(steps):
            conn.execute('INSERT INTO session_steps(session_id, position, routine_step_id, bottle_id, required, '
                         'timer_seconds, started_at, target_g, reason) VALUES (?,?,?,?,?,?,?,?,?)',
                         (sid, i, st['routine_step_id'], st['bottle_id'], st['required'], st['timer_seconds'],
                          now if i == 0 else None, st.get('target_g'), st.get('reason')))
        state = state_of(conn, conn.execute('SELECT * FROM sessions WHERE id=?', (sid,)).fetchone(), settings)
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
            raise Conflict(state_of(conn, session, settings))
        now = _now()
        if action == 'complete':
            if current['applied_at'] is None:          # "Done" without "Applied": take the scale reading now
                live = step_live(conn, current)
                if live.get('dispensed_g'):
                    conn.execute('UPDATE session_steps SET used_g=?, start_g=? WHERE id=?',
                                 (live['dispensed_g'], live.get('start_g'), step_id))
            if current['wait_until'] and clock.parse(current['wait_until']) > clock.utcnow():
                conn.execute('UPDATE session_steps SET wait_skipped=1 WHERE id=?', (step_id,))
        conn.execute('UPDATE session_steps SET status=?, resolved_at=? WHERE id=?',
                     ('completed' if action == 'complete' else 'skipped', now, step_id))
        if action == 'complete':
            mark_opened(conn, current['bottle_id'], settings)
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
        state = state_of(conn, conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone(), settings)
        _store_response(conn, event_id, state)
        return state


def mark_opened(conn, bottle_id: int, settings: Settings) -> None:
    """A bottle with no opened date is taken to be opened the first time it is used in a routine."""
    conn.execute('UPDATE bottles SET opened_on=? WHERE id=? AND opened_on IS NULL',
                 (plans.local_today(settings).isoformat(), bottle_id))


def apply(conn, settings: Settings, session_id: str, step_id: int, event_id: str, auto: bool = False) -> dict:
    """The product of the current step has been applied (button, or the bottle came back to the scale pad).
    Records the grams dispensed and starts the step's wait timer; a step without a wait is completed."""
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
        if session['outcome'] != 'in_progress' or current is None or current['id'] != step_id:
            raise Conflict(state_of(conn, session, settings))
        camera = settings.coverage_step and coverage_data.product_type(bottle_view(conn, current['bottle_id']))
        if current['applied_at'] is None:
            live = step_live(conn, current)
            now = clock.utcnow()
            # a camera step starts its absorb wait when the Apply camera is done (record_coverage)
            wait = None if camera else current['timer_seconds']
            conn.execute('UPDATE session_steps SET applied_at=?, used_g=?, start_g=?, wait_until=?, auto_applied=?, '
                         "status=CASE WHEN status='pending' THEN 'selected' ELSE status END WHERE id=?",
                         (clock.iso(now), live.get('dispensed_g') or None, live.get('start_g'),
                          clock.iso(now + timedelta(seconds=wait)) if wait else None, int(auto), step_id))
            conn.execute('UPDATE sessions SET revision=revision+1 WHERE id=?', (session_id,))
            mark_opened(conn, current['bottle_id'], settings)
            _record(conn, event_id, 'apply', session_id=session_id, step_id=step_id, bottle_id=current['bottle_id'],
                    reason='scale' if auto else 'user')
        session = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
        state = state_of(conn, session, settings)
        if _replay(conn, event_id) is not None:
            _store_response(conn, event_id, state)
    if (not state['current']['timer_seconds'] and state['current']['step_id'] == step_id
            and not state['current']['coverage']['needed']):
        return resolve_step(conn, settings, session_id, step_id, 'complete', f'{event_id}-done', state['revision'])
    return state


def record_coverage(conn, settings: Settings, session_id: str, step_id: int, body: dict) -> dict:
    """The Apply camera is done for the current step: store where the hands spread the product (linked to the
    session and step, with the step's measured grams turned into mg/cm²), then start the absorb wait, or
    complete the step if it has none. body: event_id, tracked, started_at, ended_at, touches, report, method."""
    event_id = body['event_id']
    with transaction(conn):
        replay = _replay(conn, event_id)
        if replay is not None:
            return replay
        session = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
        if not session:
            raise NotFound('Session not found')
        steps = _step_rows(conn, session_id)
        current = steps[session['current_index']] if session['current_index'] < len(steps) else None
        if (session['outcome'] != 'in_progress' or current is None or current['id'] != step_id
                or current['applied_at'] is None):
            raise Conflict(state_of(conn, session, settings))
        bottle = bottle_view(conn, current['bottle_id'])
        kind = coverage_data.product_type(bottle) or 'serum'
        fmap = coverage_data.face_map()
        touches = body.get('touches') if body.get('tracked') else None
        if touches is not None and len(touches) != len(fmap['samples']):
            raise ValueError(f"touches must have {len(fmap['samples'])} values (face map changed?)")
        method = dict(body.get('method') or {})
        method['dose'] = coverage_data.DOSE_VERSION
        d = coverage_data.dose(touches, current['used_g'], set(coverage_data.TARGETS[kind]),
                               method.get('min_frames', 3), fmap) if touches else None
        if d:
            d.pop('per_point')            # recomputable from touches + grams + method
        now = clock.utcnow()
        started = body.get('started_at')
        duration = None
        if started:
            try:
                duration = round((now - clock.parse(started.replace('Z', '+00:00'))).total_seconds(), 1)
            except ValueError:
                started = None
        if not conn.execute('SELECT 1 FROM step_coverage WHERE step_id=?', (step_id,)).fetchone():
            conn.execute(
                'INSERT INTO step_coverage(event_id, session_id, step_id, bottle_id, product_type, tracked, started_at, '
                'ended_at, duration_s, touches, report, grams, dose, method, received_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
                (event_id, session_id, step_id, current['bottle_id'], kind, int(bool(touches)), started, clock.iso(now),
                 duration, json.dumps(touches) if touches else None,
                 json.dumps(body.get('report')) if body.get('report') else None, current['used_g'],
                 json.dumps(d) if d else None, json.dumps(method), clock.iso(now)))
            wait = current['timer_seconds']
            conn.execute('UPDATE session_steps SET wait_until=? WHERE id=?',
                         (clock.iso(now + timedelta(seconds=wait)) if wait else None, step_id))
            conn.execute('UPDATE sessions SET revision=revision+1 WHERE id=?', (session_id,))
            _record(conn, event_id, 'coverage', session_id=session_id, step_id=step_id, bottle_id=current['bottle_id'],
                    reason='tracked' if touches else 'untracked')
        session = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
        state = state_of(conn, session, settings)
        _store_response(conn, event_id, state)
    if not current['timer_seconds']:
        return resolve_step(conn, settings, session_id, step_id, 'complete', f'{event_id}-done', state['revision'])
    return state


def auto_apply(conn, settings: Settings) -> None:
    """Called whenever new weights arrive or the phone polls: if the current step's bottle has just been put
    back on the pad after dispensing, mark the product as applied. A bottle with an NFC tag must have been
    recognised by it first; otherwise the phone asks, and "Use it anyway" (or a thumbs-up) applies by hand."""
    session = _in_progress(conn)
    if not session:
        return
    steps = _step_rows(conn, session['id'])
    if session['current_index'] >= len(steps):
        return
    s = steps[session['current_index']]
    if s['applied_at'] or not s['started_at']:
        return
    tag = step_tag(conn, s)
    if tag['paired'] and tag['result'] != 'match':
        return          # not known to be the right bottle: the phone asks (wrong tag / tag not read / use anyway)
    if step_live(conn, s, tag).get('returned'):
        try:
            apply(conn, settings, session['id'], s['id'], f'auto-apply-{s["id"]}', auto=True)
        except Conflict:
            pass


def feedback(conn, session_id: str, skin_feel: int | None, confidence: int | None, note: str | None) -> dict:
    with transaction(conn):
        session = conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone()
        if not session:
            raise NotFound('Session not found')
        conn.execute('UPDATE sessions SET skin_feel=?, confidence=?, feedback_note=?, feedback_at=? WHERE id=?',
                     (skin_feel, confidence, note, _now(), session_id))
        return state_of(conn, conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone())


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
        state = state_of(conn, conn.execute('SELECT * FROM sessions WHERE id=?', (session_id,)).fetchone(), settings)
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
                    'session': state_of(conn, session, settings) if session else None}
        _store_response(conn, event_id, response)
        return response


def latest_tap(conn) -> dict | None:
    e = conn.execute("SELECT * FROM events WHERE type LIKE 'nfc_%' ORDER BY id DESC LIMIT 1").fetchone()
    if not e:
        return None
    return {'tag_uid': e['tag_uid'], 'at': e['received_at'],
            'bottle': bottle_view(conn, e['bottle_id']) if e['bottle_id'] else None}
