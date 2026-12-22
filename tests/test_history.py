from datetime import date

from app import plans
from app.db import connect, init_db


def test_history_grid_today_and_streak(tmp_path):
    path = str(tmp_path / 'h.db')
    init_db(path)
    conn = connect(path)
    rows = [('a', 'AM', '2026-12-21', 'complete'), ('b', 'PM', '2026-12-20', 'partial'),
            ('c', 'AM', '2026-12-20', 'abandoned'), ('d', 'AM', '2026-12-19', 'complete'),
            ('e', 'PM', '2026-12-17', 'complete')]
    for sid, routine, day, outcome in rows:
        conn.execute("INSERT INTO sessions(id, routine, local_date, started_at, ended_at, plan_snapshot, outcome) "
                     "VALUES (?,?,?,?,?, '[]', ?)", (sid, routine, day, f'{day}T08:00:00+00:00',
                                                    f'{day}T08:10:00+00:00', outcome))
    h = plans.history(conn, date(2026, 12, 21), days=7)
    assert [c['count'] for c in h['grid']] == [0, 0, 1, 0, 1, 1, 1]       # abandoned doesn't count
    assert h['today']['AM']['outcome'] == 'complete' and 'PM' not in h['today']
    assert h['week_done'] == 4 and h['streak_days'] == 3
