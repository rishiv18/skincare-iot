from datetime import date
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
