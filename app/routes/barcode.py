"""Barcode setup: photo -> digits -> product details for the phone to confirm."""
import json

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.concurrency import run_in_threadpool

from app import lookup
from app.auth import require_key
from app.catalogue import bottles_for_product
from app.deps import get_conn

router = APIRouter(dependencies=[Depends(require_key)])

MAX_PHOTO_BYTES = 15 * 1024 * 1024


@router.post('/api/barcode/decode')
async def decode(request: Request):
    """Body: the photo itself (image/jpeg, image/png, image/heic is not supported by Pillow)."""
    data = await request.body()
    if not data:
        raise HTTPException(422, 'No photo was sent.')
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, 'Photo is too large.')
    try:
        code = await run_in_threadpool(lookup.decode_image, data)
    except lookup.BarcodeError as e:
        raise HTTPException(422, str(e))
    if not code:
        raise HTTPException(422, 'No barcode found in the photo. Fill the frame with the barcode, keep it sharp, '
                                 'and avoid glare, or type the digits instead.')
    return {'barcode': code}


@router.get('/api/barcode/{code}')
async def find(code: str, fresh: bool = False, conn=Depends(get_conn)):
    try:
        code = lookup.normalize_barcode(code)
    except lookup.BarcodeError as e:
        raise HTTPException(422, str(e))
    row = None if fresh else conn.execute('SELECT * FROM products WHERE barcode=? ORDER BY id DESC LIMIT 1',
                                          (code,)).fetchone()
    if row:
        existing = dict(row)
        existing['user_overrides'] = json.loads(existing['user_overrides'])
        existing['bottles'] = bottles_for_product(conn, existing['id'])
        return {'found': True, 'existing': existing, 'product': None, 'tried': ['this dock']}
    result = await run_in_threadpool(lookup.lookup, code)
    return {**result, 'existing': None}


@router.post('/api/label/identify')
async def identify_label(request: Request, hint: str = '', barcode: str = ''):
    """Body: a photo of the bottle's front. Returns what was read and the best Open Beauty Facts matches."""
    from app import label
    data = await request.body()
    if not data:
        raise HTTPException(422, 'No photo was sent.')
    if len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(413, 'Photo is too large.')
    try:
        seen_code = barcode if barcode.isdigit() and 6 <= len(barcode) <= 14 else None
        return await run_in_threadpool(label.identify, data, hint.split(chr(10))[:4] if hint else None, seen_code)
    except lookup.BarcodeError as e:
        raise HTTPException(422, str(e))


@router.get('/api/label/search')
async def search_label(q: str):
    from app import label
    try:
        return {'matches': await run_in_threadpool(label.search_by_name, q)}
    except Exception:
        raise HTTPException(502, "Open Beauty Facts didn't answer. Try again in a moment.")


@router.post('/api/label/ocr')
async def live_ocr(request: Request):
    """Body: a small camera frame. Returns the words found and where they are, for the live viewfinder."""
    from app import label
    data = await request.body()
    if not data or len(data) > 3 * 1024 * 1024:
        raise HTTPException(422, 'Send one small camera frame.')
    def read():
        words = label.ocr_words(data, 1280)
        words['barcode'] = lookup.decode_image(data)      # a visible barcode wins: the phone stops and looks it up
        return words
    try:
        return await run_in_threadpool(read)
    except lookup.BarcodeError as e:
        raise HTTPException(422, str(e))


@router.post('/api/products/enrich')
async def enrich_product(body: dict):
    """Body: {brand, name, barcode?}. Searches the web for the product's details (Claude + web search)."""
    from app import enrich
    try:
        return await run_in_threadpool(enrich.enrich, str(body.get('brand') or ''), str(body.get('name') or ''),
                                       body.get('barcode') or None)
    except lookup.BarcodeError as e:
        raise HTTPException(422, str(e))


@router.post('/api/photos')
async def upload_photo(request: Request):
    """Body: a photo of the bottle. Stored as the product's picture; returns {image_url}."""
    from app import enrich
    data = await request.body()
    if not data or len(data) > MAX_PHOTO_BYTES:
        raise HTTPException(422, 'Send one photo.')
    try:
        return {'image_url': await run_in_threadpool(enrich.save_photo, data)}
    except lookup.BarcodeError as e:
        raise HTTPException(422, str(e))
