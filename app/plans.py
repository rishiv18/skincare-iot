from datetime import date, timedelta
from zoneinfo import ZoneInfo

from app import clock
from app.catalogue import bottle_view
from app.config import Settings


def local_today(settings: Settings) -> date:
    return clock.utcnow().astimezone(ZoneInfo(settings.tz)).date()


def due_steps(conn, routine: str, local_date: date) -> list[dict]:
    """Ordered steps of a routine that are scheduled on local_date and use an active bottle."""
    rows = conn.execute(
        "SELECT s.id AS routine_step_id, s.position, s.bottle_id, s.required, s.timer_seconds, s.days "
        "FROM routine_steps s JOIN bottles b ON b.id = s.bottle_id "
        "WHERE s.routine = ? AND b.status = 'active' ORDER BY s.position", (routine,))
    weekday = local_date.weekday()
    return [{k: r[k] for k in ('routine_step_id', 'position', 'bottle_id', 'required', 'timer_seconds')}
            for r in rows if r['days'][weekday] == '1']


def plan_view(conn, routine: str) -> dict:
    steps = []
    for r in conn.execute('SELECT * FROM routine_steps WHERE routine=? ORDER BY position', (routine,)):
        steps.append({'id': r['id'], 'position': r['position'], 'bottle': bottle_view(conn, r['bottle_id']),
                      'required': bool(r['required']), 'days': r['days'], 'timer_seconds': r['timer_seconds']})
    return {'routine': routine, 'steps': steps}


def routine_mode(conn, routine: str) -> str:
    """'auto' (chosen daily by app/recommend.py, the default) or 'manual' (the steps saved in Plan)."""
    r = conn.execute('SELECT mode FROM routine_modes WHERE routine=?', (routine,)).fetchone()
    return r['mode'] if r else 'auto'


def set_mode(conn, routine: str, mode: str) -> None:
    conn.execute('INSERT INTO routine_modes(routine, mode) VALUES (?,?) '
                 'ON CONFLICT(routine) DO UPDATE SET mode=excluded.mode', (routine, mode))


def planned(conn, routine: str, local_date: date) -> dict:
    """Today's steps for a routine, in either mode, each with its target dose and the reason it is there."""
    from app import conditions, recommend
    from app.lookup import TYPICAL_DOSE
    cond = conditions.current(conn, local_date)
    mode = routine_mode(conn, routine)
    if mode == 'auto':
        rec = recommend.recommend(conn, routine, cond)
        return {'mode': mode, 'conditions': cond, 'steps': rec['steps'], 'left_out': rec['left_out']}
    steps = []
    for st in due_steps(conn, routine, local_date):
        b = bottle_view(conn, st['bottle_id'])
        dose = conn.execute('SELECT p.dose_g FROM bottles b JOIN products p ON p.id=b.product_id WHERE b.id=?',
                            (st['bottle_id'],)).fetchone()['dose_g']
        steps.append({**st, 'bottle': b, 'reason': 'in your plan',
                      'target_g': dose or TYPICAL_DOSE.get(b['category'], (None, None))[0]})
    return {'mode': mode, 'conditions': cond, 'steps': steps, 'left_out': []}


DONE = ('complete', 'partial')          # a routine counts as done when it was finished, even with skips


def history(conn, today: date, days: int = 84) -> dict:
    """Routines finished per day for the home screen: today's state per routine, and a day-by-day grid
    (0, 1 or 2 routines) over the last `days` days, ending today."""
    start = today - timedelta(days=days - 1)
    rows = conn.execute(
        "SELECT s.local_date, s.routine, s.outcome, s.ended_at, "
        "(SELECT COUNT(*) FROM session_steps t WHERE t.session_id=s.id AND t.status='completed') AS done, "
        "(SELECT COUNT(*) FROM session_steps t WHERE t.session_id=s.id) AS total "
        "FROM sessions s WHERE s.local_date >= ? AND s.outcome IN ('complete','partial') ORDER BY s.ended_at",
        (start.isoformat(),)).fetchall()
    by_day: dict[str, set] = {}
    today_done = {}
    for r in rows:
        by_day.setdefault(r['local_date'], set()).add(r['routine'])
        if r['local_date'] == today.isoformat():
            today_done[r['routine']] = {'outcome': r['outcome'], 'ended_at': r['ended_at'],
                                        'done': r['done'], 'total': r['total']}
    grid = []
    for i in range(days):
        d = (start + timedelta(days=i)).isoformat()
        done = by_day.get(d, set())
        grid.append({'date': d, 'count': len(done), 'AM': 'AM' in done, 'PM': 'PM' in done})
    week = grid[-7:]
    streak = 0
    for cell in reversed(grid):
        if cell['count'] == 0 and cell['date'] != today.isoformat():
            break
        streak += 1 if cell['count'] else 0
    return {'today': today_done, 'grid': grid, 'week_done': sum(c['count'] for c in week), 'week_possible': 14,
            'streak_days': streak}
