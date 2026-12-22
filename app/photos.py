"""Before/after face photos from the routine's front camera.

The phone takes them without a tap: "before" once the face is in view, facing the camera, still and untouched
(during hand washing or before the first product), "after" when the routine is finished. They are cropped to
the face from the tracker's landmarks, so days line up. Files live in face_photos/ next to the database (git
ignored, never in the exported dataset); the setting 'face_photos' (kv) turns them off.
"""
import json
from pathlib import Path

from app import clock

KINDS = ('before', 'after')
MAX_BYTES = 2_000_000


def folder(settings) -> Path:
    d = Path(settings.db_path).resolve().parent / 'face_photos'
    d.mkdir(exist_ok=True)
    return d


def enabled(conn) -> bool:
    r = conn.execute("SELECT value FROM kv WHERE key='face_photos'").fetchone()
    return r is None or r['value'] != 'off'


def set_enabled(conn, on: bool) -> None:
    conn.execute("INSERT INTO kv(key, value, updated_at) VALUES ('face_photos', ?, ?) "
                 'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                 ('on' if on else 'off', clock.iso(clock.utcnow())))


def _jpeg_size(data: bytes):
    """(width, height) of a baseline/progressive JPEG, or None if it isn't one."""
    if data[:2] != b'\xff\xd8':
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            return None
        marker, length = data[i + 1], int.from_bytes(data[i + 2:i + 4], 'big')
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], 'big'), int.from_bytes(data[i + 5:i + 7], 'big')
        i += 2 + length
    return None


def save(conn, settings, session, kind: str, data: bytes, quality: dict | None = None) -> dict:
    """Store (or replace) this session's before/after photo. Raises ValueError for a bad image."""
    if kind not in KINDS:
        raise ValueError('kind must be before or after')
    if len(data) > MAX_BYTES:
        raise ValueError('photo too large')
    size = _jpeg_size(data)
    if not size:
        raise ValueError('not a JPEG image')
    name = f"{session['local_date']}_{session['routine']}_{session['id'][:8]}_{kind}.jpg"
    (folder(settings) / name).write_bytes(data)
    conn.execute(
        'INSERT INTO face_photos(session_id, kind, local_date, routine, taken_at, file, width, height, quality) '
        'VALUES (?,?,?,?,?,?,?,?,?) ON CONFLICT(session_id, kind) DO UPDATE SET taken_at=excluded.taken_at, '
        'file=excluded.file, width=excluded.width, height=excluded.height, quality=excluded.quality',
        (session['id'], kind, session['local_date'], session['routine'], clock.iso(clock.utcnow()), name,
         size[0], size[1], json.dumps(quality) if quality else None))
    return public(conn.execute('SELECT * FROM face_photos WHERE session_id=? AND kind=?',
                               (session['id'], kind)).fetchone())


def public(r) -> dict:
    return {'id': r['id'], 'session_id': r['session_id'], 'kind': r['kind'], 'local_date': r['local_date'],
            'routine': r['routine'], 'taken_at': r['taken_at'], 'url': f"/api/photos/{r['id']}.jpg"}


def listing(conn, days: int = 60) -> list[dict]:
    return [public(r) for r in conn.execute(
        'SELECT * FROM face_photos ORDER BY local_date DESC, routine, kind LIMIT ?', (days * 4,))]


def for_session(conn, session_id: str) -> dict:
    return {r['kind']: public(r) for r in conn.execute('SELECT * FROM face_photos WHERE session_id=?', (session_id,))}


def path_of(conn, settings, photo_id: int) -> Path | None:
    r = conn.execute('SELECT file FROM face_photos WHERE id=?', (photo_id,)).fetchone()
    return folder(settings) / r['file'] if r else None


def delete(conn, settings, photo_id: int) -> bool:
    p = path_of(conn, settings, photo_id)
    if p is None:
        return False
    p.unlink(missing_ok=True)
    conn.execute('DELETE FROM face_photos WHERE id=?', (photo_id,))
    return True
