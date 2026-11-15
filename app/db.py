import json
import re
import shutil
import sqlite3
from contextlib import contextmanager
from pathlib import Path

from app import clock

SCHEMA_VERSION = 1

CATEGORY_RANK = {'Cleanser': 0, 'Toner': 1, 'Serum': 2, 'Moisturiser': 3, 'Sunscreen': 4, 'Other': 5}

SCHEMA_V1 = '''
CREATE TABLE IF NOT EXISTS readings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, timestamp TEXT NOT NULL,
  device_id TEXT NOT NULL, temperature REAL NOT NULL, humidity REAL NOT NULL);
CREATE TABLE products (
  id INTEGER PRIMARY KEY AUTOINCREMENT, barcode TEXT, brand TEXT NOT NULL DEFAULT '',
  name TEXT NOT NULL, variant TEXT, category TEXT NOT NULL DEFAULT 'Other', size TEXT,
  instructions TEXT, source TEXT, source_url TEXT, retrieved_at TEXT,
  user_overrides TEXT NOT NULL DEFAULT '[]', created_at TEXT NOT NULL);
CREATE TABLE bottles (
  id INTEGER PRIMARY KEY AUTOINCREMENT, product_id INTEGER NOT NULL REFERENCES products(id),
  led_position INTEGER, opened_on TEXT, labelled_date TEXT,
  status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','finished','discarded')),
  created_at TEXT NOT NULL);
CREATE TABLE tag_pairings (
  id INTEGER PRIMARY KEY AUTOINCREMENT, tag_uid TEXT NOT NULL,
  bottle_id INTEGER NOT NULL REFERENCES bottles(id), paired_at TEXT NOT NULL, unpaired_at TEXT);
CREATE UNIQUE INDEX tag_open ON tag_pairings(tag_uid) WHERE unpaired_at IS NULL;
CREATE UNIQUE INDEX bottle_open ON tag_pairings(bottle_id) WHERE unpaired_at IS NULL;
CREATE TABLE routine_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT, routine TEXT NOT NULL CHECK (routine IN ('AM','PM')),
  position INTEGER NOT NULL, bottle_id INTEGER NOT NULL REFERENCES bottles(id),
  required INTEGER NOT NULL DEFAULT 1,
  days TEXT NOT NULL DEFAULT '1111111' CHECK (days GLOB '[01][01][01][01][01][01][01]'),
  timer_seconds INTEGER);
CREATE TABLE plan_versions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, routine TEXT NOT NULL, effective_from TEXT NOT NULL,
  steps TEXT NOT NULL);
CREATE TABLE sessions (
  id TEXT PRIMARY KEY, routine TEXT NOT NULL, local_date TEXT NOT NULL, started_at TEXT NOT NULL,
  ended_at TEXT, plan_snapshot TEXT NOT NULL, current_index INTEGER NOT NULL DEFAULT 0,
  revision INTEGER NOT NULL DEFAULT 1,
  outcome TEXT NOT NULL DEFAULT 'in_progress'
    CHECK (outcome IN ('in_progress','complete','partial','abandoned')));
CREATE TABLE session_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id),
  position INTEGER NOT NULL, routine_step_id INTEGER, bottle_id INTEGER NOT NULL,
  required INTEGER NOT NULL, timer_seconds INTEGER,
  status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending','selected','completed','skipped')),
  started_at TEXT, selected_at TEXT, resolved_at TEXT);
CREATE TABLE events (
  id INTEGER PRIMARY KEY AUTOINCREMENT, event_id TEXT UNIQUE NOT NULL, type TEXT NOT NULL,
  event_time TEXT, received_at TEXT NOT NULL, session_id TEXT, step_id INTEGER, device_id TEXT,
  tag_uid TEXT, bottle_id INTEGER, revision INTEGER, accepted INTEGER NOT NULL DEFAULT 1,
  reason TEXT, response TEXT);
CREATE TABLE devices (device_id TEXT PRIMARY KEY, last_seen TEXT NOT NULL, last_cue_revision INTEGER);
'''


def normalize_uid(uid: str) -> str:
    compact = uid.replace(':', '').replace(' ', '').replace('-', '').upper()
    if not re.fullmatch(r'(?:[0-9A-F]{2}){4,10}', compact):
        raise ValueError('Invalid tag UID')
    return ':'.join(compact[i:i + 2] for i in range(0, len(compact), 2))


def connect(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute('PRAGMA foreign_keys=ON')
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection):
    conn.execute('BEGIN IMMEDIATE')
    try:
        yield conn
    except BaseException:
        conn.execute('ROLLBACK')
        raise
    conn.execute('COMMIT')


def _columns(conn, table):
    return {r['name'] for r in conn.execute(f'PRAGMA table_info({table})')}


def _infer_category(name: str, category: str) -> str:
    if category in CATEGORY_RANK and category != 'Other':
        return category
    lowered = name.lower()
    for known in CATEGORY_RANK:
        if known != 'Other' and known.lower() in lowered:
            return known
    return category or 'Other'


def write_plan_version(conn, routine: str, now: str) -> None:
    steps = [dict(r) for r in conn.execute(
        'SELECT bottle_id, position, required, days, timer_seconds FROM routine_steps '
        'WHERE routine=? ORDER BY position', (routine,))]
    conn.execute('INSERT INTO plan_versions(routine, effective_from, steps) VALUES (?,?,?)',
                 (routine, now, json.dumps(steps)))


def _migrate_v0_to_v1(conn, led_positions: int) -> None:
    now = clock.iso(clock.utcnow())
    has_legacy = 'products' in {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")} \
        and 'uid' in _columns(conn, 'products')
    if has_legacy:
        conn.execute('ALTER TABLE products RENAME TO legacy_products')
    for statement in SCHEMA_V1.split(';'):  # not executescript: it would COMMIT mid-transaction
        if statement.strip():
            conn.execute(statement)
    for col, decl in [('sample_id', 'TEXT'), ('seq', 'INTEGER'), ('sampled_at', 'TEXT'),
                      ('received_at', 'TEXT'), ('time_quality', 'TEXT')]:
        if col not in _columns(conn, 'readings'):
            conn.execute(f'ALTER TABLE readings ADD COLUMN {col} {decl}')
    conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS readings_sample ON readings(sample_id)')
    conn.execute("UPDATE readings SET sampled_at=timestamp, received_at=timestamp, time_quality='server' "
                 "WHERE sampled_at IS NULL")
    if not has_legacy:
        return
    legacy = [dict(r) for r in conn.execute('SELECT * FROM legacy_products ORDER BY name COLLATE NOCASE')]
    seeded = []
    for index, row in enumerate(legacy):
        category = _infer_category(row['name'], row['category'])
        pid = conn.execute('INSERT INTO products(brand, name, category, source, created_at) VALUES (?,?,?,?,?)',
                           (row['brand'], row['name'], category, 'legacy', now)).lastrowid
        led = index if index < led_positions else None
        bid = conn.execute('INSERT INTO bottles(product_id, led_position, created_at) VALUES (?,?,?)',
                           (pid, led, now)).lastrowid
        conn.execute('INSERT INTO tag_pairings(tag_uid, bottle_id, paired_at) VALUES (?,?,?)',
                     (row['uid'], bid, now))
        seeded.append((CATEGORY_RANK.get(category, 5), row['name'].lower(), category, row['routine'], bid))
    seeded.sort()
    for routine in ('AM', 'PM'):
        position = 0
        for _, _, category, legacy_routine, bid in seeded:
            if legacy_routine not in (routine, 'Both'):
                continue
            if routine == 'PM' and category == 'Sunscreen':
                continue
            conn.execute('INSERT INTO routine_steps(routine, position, bottle_id) VALUES (?,?,?)',
                         (routine, position, bid))
            position += 1
        write_plan_version(conn, routine, now)


def init_db(path: str, led_positions: int = 5) -> None:
    existed = Path(path).exists() and Path(path).stat().st_size > 0
    conn = connect(path)
    try:
        version = conn.execute('PRAGMA user_version').fetchone()[0]
        if version >= SCHEMA_VERSION:
            return
        if existed:
            backup = Path(f'{path}.backup-v{version}')
            if not backup.exists():
                conn.close()
                shutil.copy(path, backup)
                conn = connect(path)
        with transaction(conn):
            # another process may have migrated while we waited for the write lock
            if conn.execute('PRAGMA user_version').fetchone()[0] >= SCHEMA_VERSION:
                return
            _migrate_v0_to_v1(conn, led_positions)
            conn.execute(f'PRAGMA user_version={SCHEMA_VERSION}')
    finally:
        conn.close()
