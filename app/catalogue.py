import sqlite3

from app import clock

BOTTLE_SQL = '''
SELECT b.id AS bottle_id, b.product_id, p.name, p.brand, p.category, p.variant, p.size, p.image_url, p.dose_note,
       p.ingredients, p.period_after_opening, p.store_min_c, p.store_max_c, p.application, p.area,
       b.led_position, b.status, b.opened_on, b.labelled_date, b.expiry_date, t.tag_uid
FROM bottles b JOIN products p ON p.id = b.product_id
LEFT JOIN tag_pairings t ON t.bottle_id = b.id AND t.unpaired_at IS NULL
'''


def bottle_view(conn: sqlite3.Connection, bottle_id: int) -> dict | None:
    row = conn.execute(BOTTLE_SQL + ' WHERE b.id = ?', (bottle_id,)).fetchone()
    return dict(row) if row else None


def bottles_for_product(conn, product_id: int) -> list[dict]:
    return [dict(r) for r in conn.execute(BOTTLE_SQL + ' WHERE b.product_id = ? ORDER BY b.id', (product_id,))]


def resolve_tag(conn: sqlite3.Connection, uid: str) -> sqlite3.Row | None:
    """The active bottle (joined with its product) that a tag is currently paired to."""
    return conn.execute(BOTTLE_SQL + " WHERE t.tag_uid = ? AND b.status = 'active'", (uid,)).fetchone()


def led_taken(conn, position: int, except_bottle: int | None = None) -> bool:
    return conn.execute("SELECT 1 FROM bottles WHERE led_position=? AND status='active' AND id IS NOT ?",
                        (position, except_bottle)).fetchone() is not None


def unpair_bottle(conn, bottle_id: int) -> None:
    conn.execute('UPDATE tag_pairings SET unpaired_at=? WHERE bottle_id=? AND unpaired_at IS NULL',
                 (clock.iso(clock.utcnow()), bottle_id))


def pair(conn, bottle_id: int, uid: str) -> None:
    now = clock.iso(clock.utcnow())
    conn.execute('UPDATE tag_pairings SET unpaired_at=? WHERE (tag_uid=? OR bottle_id=?) AND unpaired_at IS NULL',
                 (now, uid, bottle_id))
    conn.execute('INSERT INTO tag_pairings(tag_uid, bottle_id, paired_at) VALUES (?,?,?)', (uid, bottle_id, now))
