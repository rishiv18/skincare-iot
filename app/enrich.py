"""Auto-complete product details from the web, for products the open databases lack or describe poorly.

Claude searches the web (the brand's own site first, then large retailers), reads the product page and
returns the details as JSON, with the pages it used, so the user can check them before saving.
Needs ANTHROPIC_API_KEY (scripts/run_server.ps1 loads it from .anthropic_key). Each call costs a few cents
and takes 20-60 s, so the phone only calls it when the user taps "Auto-complete from the web".
"""
import io
import json
import os
import uuid
from pathlib import Path

import requests

from app.lookup import BarcodeError, with_dose

MODEL = 'claude-opus-5-5'
CATEGORIES = ['Cleanser', 'Toner', 'Serum', 'Moisturiser', 'Sunscreen', 'Other']
FIELDS = ['name', 'brand', 'category', 'size', 'ingredients', 'how_to_use', 'dose_g',
          'period_after_opening', 'time_of_day', 'application', 'area', 'image_url']

SCHEMA = {
    'type': 'object',
    'properties': {
        'found': {'type': 'boolean', 'description': 'false if the exact product could not be identified'},
        'name': {'type': 'string', 'description': 'product name without the brand'},
        'brand': {'type': 'string'},
        'category': {'type': 'string', 'enum': CATEGORIES},
        'size': {'type': 'string', 'description': 'e.g. "30 ml", empty if unknown'},
        'ingredients': {'type': 'string', 'description': 'full INCI list, comma separated, empty if unknown'},
        'how_to_use': {'type': 'string', 'description': "the brand's directions, one or two sentences"},
        'dose_g': {'type': ['number', 'null'],
                   'description': 'grams per application if the directions state an amount (drops ~0.03 g each, '
                                  'pumps ~0.3 g); null if not stated'},
        'period_after_opening': {'type': 'string', 'description': 'e.g. "12M", empty if unknown'},
        'time_of_day': {'type': 'string', 'enum': ['AM', 'PM', 'both', ''],
                        'description': 'when the brand says to use it (morning, evening, both); empty if not stated'},
        'storage_max_c': {'type': ['number', 'null'], 'description': 'highest storage temperature the brand or '
                          'pack states (e.g. "store below 25 °C" -> 25); null if not stated'},
        'application': {'type': 'string', 'enum': ['leave_on', 'rinse_off', ''],
                        'description': 'whether it is rinsed off or left on the skin'},
        'area': {'type': 'string', 'enum': ['face', 'eye', 'spot', ''],
                 'description': 'where it is applied: whole face, eye area, or spots only'},
        'leave_on_minutes': {'type': ['number', 'null'],
                             'description': 'minutes to leave it on or wait before the next step, if the '
                                            'directions say (e.g. a mask); null otherwise'},
        'image_url': {'type': 'string', 'description': 'direct https URL of a product packshot image (.jpg/.png/.webp), '
                                                      'empty if none found'},
        'sources': {'type': 'array', 'items': {'type': 'string'}, 'description': 'URLs the details came from'},
    },
    'required': ['found', 'name', 'brand', 'category', 'size', 'ingredients', 'how_to_use', 'dose_g',
                 'period_after_opening', 'time_of_day', 'leave_on_minutes', 'storage_max_c', 'application', 'area',
                 'image_url', 'sources'],
    'additionalProperties': False,
}

PROMPT = """Find this skincare product on the web and fill in its details.
Product: {brand} {name}{barcode}

Use web search. Prefer the brand's official product page; otherwise a large retailer (e.g. Boots, Sephora,
Cult Beauty, LookFantastic, Ulta) or INCIDecoder for the ingredient list. Make sure it is the same product
(same name and variant, not a similar one from the same brand). Copy the ingredient list exactly as published.
Leave a field empty (or null) if you can't find it rather than guessing, and set found=false if you cannot
identify the exact product. List the URLs you used in sources."""


def enrich(brand: str, name: str, barcode: str | None = None) -> dict:
    if not os.environ.get('ANTHROPIC_API_KEY'):
        raise BarcodeError('Auto-complete needs a Claude API key (.anthropic_key on the laptop).')
    if not (name or '').strip():
        raise BarcodeError('Give the product a name first.')
    import anthropic

    client = anthropic.Anthropic()
    tools = [{'type': 'web_search_20260318', 'name': 'web_search', 'max_uses': 5},
             {'type': 'web_fetch_20260318', 'name': 'web_fetch', 'max_uses': 4}]
    messages = [{'role': 'user', 'content': PROMPT.format(
        brand=brand or '', name=name, barcode=f' (barcode {barcode})' if barcode else '')}]
    extra = {}
    try:
        for _ in range(6):                      # resume server-side tool turns that pause, at most 5 times
            response = client.messages.create(
                model=MODEL, max_tokens=8000, tools=tools, messages=messages,
                output_config={'effort': 'medium', 'format': {'type': 'json_schema', 'schema': SCHEMA}}, **extra)
            if getattr(response, 'container', None):
                extra = {'container': response.container.id}
            if response.stop_reason != 'pause_turn':
                break
            messages.append({'role': 'assistant', 'content': response.content})
    except anthropic.AuthenticationError:
        raise BarcodeError('Claude rejected the API key. Check the key in .anthropic_key.')
    except anthropic.RateLimitError:
        raise BarcodeError('Claude is rate limited right now. Try again shortly.')
    except anthropic.APIStatusError as e:
        raise BarcodeError(f'Auto-complete failed ({e.status_code}: {getattr(e, "message", "")[:120]}).')
    except anthropic.APIConnectionError:
        raise BarcodeError("Can't reach Claude. Check the laptop's internet connection.")
    if response.stop_reason == 'refusal':
        raise BarcodeError('Claude declined this request.')
    if response.stop_reason == 'pause_turn':
        raise BarcodeError('The web search took too long. Try again.')
    text = next((b.text for b in reversed(response.content) if b.type == 'text'), '')
    try:
        data = json.loads(text)
    except ValueError:
        raise BarcodeError('Auto-complete returned an unreadable answer. Try again.')
    if not data.get('found'):
        return {'found': False, 'sources': data.get('sources', [])}
    out = {k: data[k] for k in FIELDS if data.get(k) not in (None, '')}
    out['found'] = True
    out['sources'] = [u for u in data.get('sources', []) if u.startswith('http')][:5]
    out['source'] = 'web'
    if data.get('storage_max_c'):
        out['store_max_c'] = float(data['storage_max_c'])
    if data.get('leave_on_minutes'):
        out['leave_on_s'] = int(round(data['leave_on_minutes'] * 60))
    out['source_url'] = out['sources'][0] if out['sources'] else None
    if out.get('how_to_use'):
        out['dose_note'] = out.pop('how_to_use')
    if 'category' in out and 'dose_g' not in out:
        with_dose(out)                                   # typical dose for the type if the page gives none
    if out.get('image_url', '').startswith('http'):
        out['image_url'] = fetch_photo(out['image_url'])   # None if it can't be downloaded
    if not out.get('image_url'):
        out.pop('image_url', None)
    return out


# ---------- product pictures, kept on the laptop ----------

PHOTOS = Path(__file__).resolve().parent.parent / 'static' / 'product_photos'
PHOTO_URL = '/static/product_photos/'


def save_photo(data: bytes, max_side: int = 800) -> str:
    """Store a picture as a small JPEG and return the URL the phone can show it at."""
    from PIL import Image, ImageOps
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('RGB')
    except Exception:
        raise BarcodeError('That picture could not be read.')
    image.thumbnail((max_side, max_side))
    PHOTOS.mkdir(parents=True, exist_ok=True)
    name = f'{uuid.uuid4().hex}.jpg'
    image.save(PHOTOS / name, 'JPEG', quality=85)
    return PHOTO_URL + name


def fetch_photo(url: str) -> str | None:
    """Download a product picture from the web and keep a copy (web images move or block hotlinking)."""
    try:
        r = requests.get(url, timeout=15, stream=True, headers={'User-Agent': 'Mozilla/5.0 (skincare-dock coursework)'})
        r.raise_for_status()
        if not r.headers.get('Content-Type', '').startswith('image/'):
            return None
        data = r.raw.read(8 * 1024 * 1024 + 1, decode_content=True)
        if len(data) > 8 * 1024 * 1024:
            return None
        return save_photo(data)
    except (requests.RequestException, BarcodeError):
        return None
