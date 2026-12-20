import json
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from app import care, clock, plans
from app.auth import require_key
from app.catalogue import bottle_view, bottles_for_product, led_taken, pair, resolve_tag, unpair_bottle
from app.db import normalize_uid, transaction, write_plan_version
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])

PRODUCT_FIELDS = ('name', 'brand', 'category', 'variant', 'size', 'instructions', 'barcode', 'ingredients', 'image_url',
                  'dose_g', 'dose_note', 'period_after_opening', 'time_of_day', 'leave_on_s', 'store_min_c', 'store_max_c', 'application', 'area')


class ProductIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brand: str = Field(default='', max_length=120)
    category: str = Field(default='Other', max_length=60)
    variant: str | None = Field(default=None, max_length=120)
    size: str | None = Field(default=None, max_length=60)
    instructions: str | None = Field(default=None, max_length=2000)
    barcode: str | None = Field(default=None, pattern=r'^\d{6,14}$')
    ingredients: str | None = Field(default=None, max_length=5000)
    image_url: str | None = Field(default=None, max_length=500)
    dose_g: float | None = Field(default=None, ge=0, le=50)
    dose_note: str | None = Field(default=None, max_length=300)
    period_after_opening: str | None = Field(default=None, max_length=40)
    time_of_day: Literal['AM', 'PM', 'both'] | None = None      # None: decided from the product
    leave_on_s: int | None = Field(default=None, ge=0, le=3600)  # None: decided from the product
    store_min_c: float | None = Field(default=None, ge=-20, le=40)
    store_max_c: float | None = Field(default=None, ge=0, le=60)
    application: Literal['leave_on', 'rinse_off'] | None = None
    area: Literal['face', 'eye', 'spot'] | None = None
    source: Literal['user', 'openbeautyfacts', 'upcitemdb', 'web'] = 'user'
    source_url: str | None = Field(default=None, max_length=500)


class ProductPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    brand: str | None = Field(default=None, max_length=120)
    category: str | None = Field(default=None, max_length=60)
    variant: str | None = Field(default=None, max_length=120)
    size: str | None = Field(default=None, max_length=60)
    instructions: str | None = Field(default=None, max_length=2000)
    barcode: str | None = Field(default=None, pattern=r'^\d{6,14}$')
    ingredients: str | None = Field(default=None, max_length=5000)
    image_url: str | None = Field(default=None, max_length=500)
    dose_g: float | None = Field(default=None, ge=0, le=50)
    dose_note: str | None = Field(default=None, max_length=300)
    period_after_opening: str | None = Field(default=None, max_length=40)
    time_of_day: Literal['AM', 'PM', 'both'] | None = None      # None: decided from the product
    leave_on_s: int | None = Field(default=None, ge=0, le=3600)  # None: decided from the product
    store_min_c: float | None = Field(default=None, ge=-20, le=40)
    store_max_c: float | None = Field(default=None, ge=0, le=60)
    application: Literal['leave_on', 'rinse_off'] | None = None
    area: Literal['face', 'eye', 'spot'] | None = None
    # Set when the details come from a barcode/label lookup rather than the user typing them:
    # the fields are then not recorded as user overrides, and the source is stored.
    from_lookup: bool = False
    source: Literal['user', 'openbeautyfacts', 'upcitemdb', 'web'] | None = None
    source_url: str | None = Field(default=None, max_length=500)


class BottleIn(BaseModel):
    product_id: int
    led_position: int | None = None
    opened_on: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    expiry_date: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')


class BottlePatch(BaseModel):
    led_position: int | None = None
    status: Literal['active', 'finished', 'discarded'] | None = None
    opened_on: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')
    labelled_date: str | None = None
    expiry_date: str | None = Field(default=None, pattern=r'^\d{4}-\d{2}-\d{2}$')


class TagIn(BaseModel):
    uid: str


class LegacyProduct(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    brand: str = Field(default='', max_length=120)
    category: str = Field(default='Other', max_length=60)
    routine: Literal['AM', 'PM', 'Both'] = 'Both'


def uid_or_422(uid: str) -> str:
    try:
        return normalize_uid(uid)
    except ValueError:
        raise HTTPException(422, 'Invalid tag UID')


def check_led(request: Request, conn, position: int | None, bottle_id: int | None = None) -> None:
    if position is None:
        return
    limit = request.app.state.settings.led_positions
    if not 0 <= position < limit:
        raise HTTPException(422, f'LED position must be between 0 and {limit - 1}')
    if led_taken(conn, position, bottle_id):
        raise HTTPException(409, f'LED position {position} is already used by another bottle')


def product_row(conn, product_id: int) -> dict:
    row = conn.execute('SELECT * FROM products WHERE id=?', (product_id,)).fetchone()
    if not row:
        raise HTTPException(404, 'Product not found')
    return dict(row)


def insert_product(conn, p: ProductIn | LegacyProduct, source: str) -> int:
    data = p.model_dump()
    now = clock.iso(clock.utcnow())
    source = data.get('source') or source
    return conn.execute(
        'INSERT INTO products(name, brand, category, variant, size, instructions, barcode, source, source_url, '
        'retrieved_at, ingredients, image_url, dose_g, dose_note, period_after_opening, time_of_day, leave_on_s, '
        'store_min_c, store_max_c, application, area, created_at) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        (data['name'].strip(), data.get('brand', '').strip(), data.get('category') or 'Other', data.get('variant'),
         data.get('size'), data.get('instructions'), data.get('barcode'), source, data.get('source_url'),
         now if source not in ('user', 'legacy') else None, data.get('ingredients'), data.get('image_url'),
         data.get('dose_g'), data.get('dose_note'), data.get('period_after_opening'), data.get('time_of_day'),
         data.get('leave_on_s'), data.get('store_min_c'), data.get('store_max_c'), data.get('application'),
         data.get('area'), now)).lastrowid


def remove_from_plans(conn, bottle_id: int) -> None:
    now = clock.iso(clock.utcnow())
    routines = [r['routine'] for r in conn.execute('SELECT DISTINCT routine FROM routine_steps WHERE bottle_id=?',
                                                   (bottle_id,))]
    for routine in routines:
        conn.execute('DELETE FROM routine_steps WHERE routine=? AND bottle_id=?', (routine, bottle_id))
        for position, row in enumerate(conn.execute('SELECT id FROM routine_steps WHERE routine=? ORDER BY position',
                                                    (routine,)).fetchall()):
            conn.execute('UPDATE routine_steps SET position=? WHERE id=?', (position, row['id']))
        write_plan_version(conn, routine, now)


def insert_bottle(conn, product_id: int, led_position: int | None, opened_on: str | None = None,
                  expiry_date: str | None = None) -> int:
    return conn.execute('INSERT INTO bottles(product_id, led_position, opened_on, expiry_date, created_at) '
                        'VALUES (?,?,?,?,?)', (product_id, led_position, opened_on, expiry_date,
                                               clock.iso(clock.utcnow()))).lastrowid


@router.get('/api/products')
def list_products(request: Request, conn=Depends(get_conn)):
    """Every product with its bottles; each active bottle carries its care: use-by date, storage exposure
    (from the dock's temperature readings) and how it is applied."""
    products = [dict(r) for r in conn.execute('SELECT * FROM products ORDER BY name COLLATE NOCASE')]
    series = care.readings(conn, clock.utcnow())
    today = plans.local_today(request.app.state.settings)
    for p in products:
        p['user_overrides'] = json.loads(p['user_overrides'])
        p['bottles'] = bottles_for_product(conn, p['id'])
        for b in p['bottles']:
            if b['status'] == 'active':
                b['care'] = care.bottle_care({**p, **b}, series, today)
    return products


@router.post('/api/products')
def create_product(p: ProductIn, conn=Depends(get_conn)):
    with transaction(conn):
        pid = insert_product(conn, p, 'user')
    return product_row(conn, pid)


@router.patch('/api/products/{product_id}')
def patch_product(product_id: int, p: ProductPatch, conn=Depends(get_conn)):
    changes = p.model_dump(exclude_unset=True)
    from_lookup = changes.pop('from_lookup', False)
    with transaction(conn):
        current = product_row(conn, product_id)
        if from_lookup:
            overrides = set(json.loads(current['user_overrides'])) - set(changes)
            changes['retrieved_at'] = clock.iso(clock.utcnow())
        else:
            overrides = set(json.loads(current['user_overrides'])) | (set(changes) - {'source', 'source_url'})
        for field, value in changes.items():
            conn.execute(f'UPDATE products SET {field}=? WHERE id=?', (value, product_id))
        conn.execute('UPDATE products SET user_overrides=? WHERE id=?', (json.dumps(sorted(overrides)), product_id))
    return product_row(conn, product_id)


@router.post('/api/bottles')
def create_bottle(b: BottleIn, request: Request, conn=Depends(get_conn)):
    with transaction(conn):
        product_row(conn, b.product_id)
        check_led(request, conn, b.led_position)
        bid = insert_bottle(conn, b.product_id, b.led_position, b.opened_on, b.expiry_date)
    return bottle_view(conn, bid)


@router.patch('/api/bottles/{bottle_id}')
def patch_bottle(bottle_id: int, b: BottlePatch, request: Request, conn=Depends(get_conn)):
    changes = b.model_dump(exclude_unset=True)
    with transaction(conn):
        if not bottle_view(conn, bottle_id):
            raise HTTPException(404, 'Bottle not found')
        if 'led_position' in changes:
            check_led(request, conn, changes['led_position'], bottle_id)
        for field, value in changes.items():
            conn.execute(f'UPDATE bottles SET {field}=? WHERE id=?', (value, bottle_id))
        if changes.get('status') in ('finished', 'discarded'):
            unpair_bottle(conn, bottle_id)
            remove_from_plans(conn, bottle_id)
    return bottle_view(conn, bottle_id)


@router.put('/api/bottles/{bottle_id}/tag')
def pair_tag(bottle_id: int, t: TagIn, conn=Depends(get_conn)):
    uid = uid_or_422(t.uid)
    with transaction(conn):
        bottle = bottle_view(conn, bottle_id)
        if not bottle:
            raise HTTPException(404, 'Bottle not found')
        if bottle['status'] != 'active':
            raise HTTPException(409, 'Only active bottles can be paired')
        pair(conn, bottle_id, uid)
    return bottle_view(conn, bottle_id)


@router.put('/api/tags/{uid}')
def legacy_assign(uid: str, p: LegacyProduct, conn=Depends(get_conn)):
    uid = uid_or_422(uid)
    with transaction(conn):
        existing = resolve_tag(conn, uid)
        if existing:
            bid = existing['bottle_id']
            conn.execute('UPDATE products SET name=?, brand=?, category=? WHERE id=?',
                         (p.name.strip(), p.brand.strip(), p.category, existing['product_id']))
        else:
            bid = insert_bottle(conn, insert_product(conn, p, 'user'), None)
            pair(conn, bid, uid)
    return {'saved': True, 'bottle': bottle_view(conn, bid)}
