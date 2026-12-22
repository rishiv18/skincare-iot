"""Dock power mode: 'on' (scale, NFC reader and Wi-Fi fully awake) or 'standby' (only the temperature sensor:
HX711 powered down, NFC reader asleep, CPU slowed, Wi-Fi modem sleep between uploads).

The laptop decides; the dock is told in the reply to each upload (readings every 30 s in standby, so it wakes
within ~30 s) and reports the mode it is in. A true "off" needs a hardware power switch, so it isn't offered.

Automatic rule, first match wins:
1. The user's setting in the app: 'on' or 'standby' (default 'auto').
2. A routine is running, or a zero/calibrate request is waiting  -> on.
3. The phone app was open in the last APP_AWAKE_S                -> on (opening the app wakes the dock).
4. Usual routine times (local): ROUTINE_WINDOWS                   -> on.
5. Otherwise                                                      -> standby.
"""
from datetime import timedelta
from zoneinfo import ZoneInfo

from app import clock

VERSION = 'power-v1'
MODES = ('on', 'standby')
SETTINGS = ('auto', 'on', 'standby')
APP_AWAKE_S = 600                    # app opened in the last 10 min
APP_NOTE_EVERY_S = 30                # write the app's last-seen time at most this often
ROUTINE_WINDOWS = ((6 * 60, 11 * 60), (19 * 60, 24 * 60))     # 06:00-11:00 and 19:00-24:00, minutes
STANDBY_ONLINE_S = 75                # a dock in standby uploads every 30 s; online if seen this recently


def _get(conn, key):
    r = conn.execute('SELECT value, updated_at FROM kv WHERE key=?', (key,)).fetchone()
    return (r['value'], r['updated_at']) if r else (None, None)


def _set(conn, key, value, now_iso):
    conn.execute('INSERT INTO kv(key, value, updated_at) VALUES (?,?,?) '
                 'ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at',
                 (key, value, now_iso))


def setting(conn) -> str:
    return _get(conn, 'dock_power')[0] or 'auto'


def set_setting(conn, value: str) -> None:
    _set(conn, 'dock_power', value, clock.iso(clock.utcnow()))


def note_app(conn, now=None) -> None:
    """The phone app asked for something: keep the dock awake for a while."""
    now = now or clock.utcnow()
    _, at = _get(conn, 'app_seen')
    if at is None or (now - clock.parse(at)).total_seconds() >= APP_NOTE_EVERY_S:
        _set(conn, 'app_seen', '1', clock.iso(now))


def note_dock(conn, device_id: str, mode: str | None) -> None:
    if mode in MODES:
        conn.execute('UPDATE devices SET power=? WHERE device_id=?', (mode, device_id))


def desired(conn, settings, now=None) -> tuple[str, str]:
    """(mode, reason)."""
    now = now or clock.utcnow()
    choice = setting(conn)
    if choice in MODES:
        return choice, 'your setting'
    if conn.execute("SELECT 1 FROM sessions WHERE outcome='in_progress'").fetchone():
        return 'on', 'routine running'
    if conn.execute('SELECT 1 FROM scale_log WHERE done_at IS NULL').fetchone():
        return 'on', 'scale request waiting'
    _, at = _get(conn, 'app_seen')
    if at and (now - clock.parse(at)).total_seconds() < APP_AWAKE_S:
        return 'on', 'app open'
    local = now.astimezone(ZoneInfo(settings.tz))
    minute = local.hour * 60 + local.minute
    if any(a <= minute < b for a, b in ROUTINE_WINDOWS):
        return 'on', 'routine time'
    return 'standby', 'quiet time'


def dock_row(conn):
    """The dock that reported most recently (devices that never reported a mode are test clients)."""
    return conn.execute('SELECT device_id, last_seen, power FROM devices WHERE power IS NOT NULL '
                        'ORDER BY last_seen DESC LIMIT 1').fetchone()


def online(conn, settings, now=None) -> bool:
    """Seen within dock_offline_s, or within STANDBY_ONLINE_S while in standby (it uploads every 30 s)."""
    now = now or clock.utcnow()
    fresh = clock.iso(now - timedelta(seconds=settings.dock_offline_s))
    if conn.execute('SELECT 1 FROM devices WHERE last_seen >= ?', (fresh,)).fetchone():
        return True
    calm = clock.iso(now - timedelta(seconds=STANDBY_ONLINE_S))
    return conn.execute("SELECT 1 FROM devices WHERE power='standby' AND last_seen >= ?", (calm,)).fetchone() is not None


def status(conn, settings, now=None) -> dict:
    """What the app shows: the mode wanted, the mode the dock reports, and whether it is waking up."""
    mode, why = desired(conn, settings, now)
    row = dock_row(conn)
    reported = row['power'] if row else None
    alive = online(conn, settings, now)
    return {'setting': setting(conn), 'desired': mode, 'reason': why, 'reported': reported if alive else None,
            'online': alive, 'waking': alive and mode == 'on' and reported == 'standby'}
