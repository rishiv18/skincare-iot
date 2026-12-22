import sqlite3
from pathlib import Path

from app.db import init_db
from tests.conftest import query


def count(db, table):
    return query(db, f'SELECT COUNT(*) FROM {table}')[0][0]


def test_migrates_real_db(real_db_copy):
    init_db(str(real_db_copy))
    assert count(real_db_copy, 'readings') == 281
    assert count(real_db_copy, 'weather_readings') == 161
    assert count(real_db_copy, 'products') == 4
    assert count(real_db_copy, 'bottles') == 4
    assert query(real_db_copy, 'SELECT COUNT(*) FROM tag_pairings WHERE unpaired_at IS NULL')[0][0] == 4
    assert count(real_db_copy, 'scans') == 29
    assert query(real_db_copy, 'PRAGMA user_version')[0][0] == 10
    assert Path(str(real_db_copy) + '.backup-v0').exists()
    r = query(real_db_copy, 'SELECT * FROM readings ORDER BY id LIMIT 1')[0]
    assert r['sampled_at'] == r['timestamp'] == r['received_at']
    assert r['time_quality'] == 'server'


def plan_names(db, routine):
    return [r[0] for r in query(db, '''
        SELECT p.name FROM routine_steps s JOIN bottles b ON b.id=s.bottle_id
        JOIN products p ON p.id=b.product_id WHERE s.routine=? ORDER BY s.position''', (routine,))]


def test_seeded_plans(real_db_copy):
    init_db(str(real_db_copy))
    expected = ['Cleanser', 'toner', '24Hour Moistruriser', 'Moisturising lotion']
    assert plan_names(real_db_copy, 'AM') == expected
    assert plan_names(real_db_copy, 'PM') == expected
    assert count(real_db_copy, 'plan_versions') == 2
    steps = query(real_db_copy, 'SELECT required, days, timer_seconds FROM routine_steps')
    assert all(s['required'] == 1 and s['days'] == '1111111' and s['timer_seconds'] is None for s in steps)


def test_other_category_inferred_from_name(real_db_copy):
    # 'toner' was saved with category 'Other'; the name names a known category
    init_db(str(real_db_copy))
    assert query(real_db_copy, "SELECT category FROM products WHERE name='toner'")[0][0] == 'Toner'


def test_init_is_idempotent(real_db_copy):
    init_db(str(real_db_copy))
    backup = Path(str(real_db_copy) + '.backup-v0')
    mtime = backup.stat().st_mtime
    init_db(str(real_db_copy))
    assert count(real_db_copy, 'products') == 4
    assert count(real_db_copy, 'routine_steps') == 8
    assert backup.stat().st_mtime == mtime


def test_fresh_db(tmp_path):
    db = tmp_path / 'new.db'
    init_db(str(db))
    assert query(db, 'PRAGMA user_version')[0][0] == 10
    for t in ['products', 'bottles', 'tag_pairings', 'routine_steps', 'plan_versions',
              'sessions', 'session_steps', 'events', 'devices', 'readings', 'weights', 'usage_events']:
        assert count(db, t) == 0
    assert not Path(str(db) + '.backup-v0').exists()


def test_connection_usable_from_another_thread(tmp_path):
    # FastAPI may run a dependency and its endpoint on different threadpool threads
    import threading
    from app.db import connect
    conn = connect(str(tmp_path / 'x.db'))
    errors = []

    def use():
        try:
            conn.execute('SELECT 1')
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    t = threading.Thread(target=use)
    t.start()
    t.join()
    conn.close()
    assert errors == []


def test_concurrent_first_start_migrates_once(real_db_copy):
    # run_server.ps1 starts the dock and phone servers together on the same DB
    import threading
    errors = []

    def boot():
        try:
            init_db(str(real_db_copy))
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=boot) for _ in range(2)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert errors == []
    assert count(real_db_copy, 'products') == 4


def test_v1_db_upgrades_to_v2_without_touching_data(real_db_copy):
    init_db(str(real_db_copy))
    conn = sqlite3.connect(real_db_copy)
    conn.execute('DROP TABLE weights')
    conn.execute('DROP TABLE usage_events')
    conn.execute('PRAGMA user_version=1')
    conn.close()
    init_db(str(real_db_copy))
    assert query(real_db_copy, 'PRAGMA user_version')[0][0] == 10
    assert count(real_db_copy, 'weights') == 0
    assert count(real_db_copy, 'readings') == 281
    assert Path(str(real_db_copy) + '.backup-v1').exists()


def test_v3_database_gains_routine_columns(tmp_path):
    from app.db import init_db
    db = tmp_path / 'v3.db'
    init_db(str(db))
    conn = sqlite3.connect(db)
    conn.execute('PRAGMA user_version=3')
    conn.commit()
    conn.close()
    init_db(str(db))
    cols = {r[1] for r in query(db, 'PRAGMA table_info(session_steps)')}
    assert {'target_g', 'applied_at', 'wait_until', 'used_g'} <= cols
    assert {'time_of_day', 'leave_on_s', 'store_max_c', 'application', 'area'} <=         {r[1] for r in query(db, 'PRAGMA table_info(products)')}
    assert 'expiry_date' in {r[1] for r in query(db, 'PRAGMA table_info(bottles)')}
    assert query(db, "SELECT name FROM sqlite_master WHERE name='routine_modes'")
    assert query(db, 'PRAGMA user_version')[0][0] == 10
