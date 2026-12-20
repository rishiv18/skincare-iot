"""Identify a product from a photo of its label (for bottles whose barcode is gone or out of reach).

1. Read the label: Claude vision when configured (better on curved, glossy, stylised labels), otherwise the
   Windows built-in OCR engine on this laptop (free, offline).
2. Search Open Beauty Facts with the brand and product name read from the label.
3. Rank the results by how many of each candidate's words appear on the label, and return the best few.
   The user picks one; its barcode then goes through the normal lookup (app/lookup.py).

Reader choice: SKINCARE_LABEL_READER = 'claude' | 'ocr' | 'auto' (default: Claude if ANTHROPIC_API_KEY is set).
"""
import asyncio
import base64
import io
import logging
import json
import os
import re
from concurrent.futures import ThreadPoolExecutor
from difflib import SequenceMatcher

import requests

from app.lookup import HEADERS, TIMEOUT_S, BarcodeError

SEARCH_URL = 'https://world.openbeautyfacts.org/cgi/search.pl'
SEARCH_FIELDS = 'code,brands,product_name,product_name_en,generic_name,image_front_small_url,quantity'
CLAUDE_MODEL = 'claude-opus-5-5'
MAX_MATCHES = 6
# Words that appear on most labels and say nothing about which product it is.
STOPWORDS = {'the', 'and', 'for', 'with', 'skin', 'all', 'types', 'face', 'facial', 'ml', 'fl', 'oz', 'new', 'dry',
             'normal', 'very', 'to', 'of', 'de', 'la', 'le', 'et', 'pour', 'peau', 'peaux', 'en', 'du', 'des',
             'dermatologist', 'developed', 'tested', 'recommended', 'free', 'fragrance', 'paraben', 'non', 'comedogenic'}

log = logging.getLogger(__name__)


# ---------- reading the label ----------

def reader() -> str:
    choice = (os.environ.get('SKINCARE_LABEL_READER') or 'auto').lower()
    if choice == 'auto':
        return 'claude' if os.environ.get('ANTHROPIC_API_KEY') else 'ocr'
    return choice


def _prepare(data: bytes, max_side: int):
    from PIL import Image, ImageOps
    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('RGB')
    except Exception as e:
        raise BarcodeError(f'Could not read the photo: {e}')
    image.thumbnail((max_side, max_side))
    return image


def ocr_words(data: bytes, max_side: int = 2000) -> dict:
    """Every line and word Windows OCR finds, with boxes as fractions of the image (0-1), so the phone can
    draw them over its live camera view. Lines are sorted biggest text first."""
    from winrt.windows.graphics.imaging import BitmapDecoder
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.storage.streams import DataWriter, InMemoryRandomAccessStream

    image = _prepare(data, max_side)
    png = io.BytesIO()
    image.save(png, 'PNG')
    W, H = image.size

    async def run():
        stream = InMemoryRandomAccessStream()
        writer = DataWriter(stream)
        writer.write_bytes(png.getvalue())
        await writer.store_async()
        await writer.flush_async()
        writer.detach_stream()
        stream.seek(0)
        bitmap = await (await BitmapDecoder.create_async(stream)).get_software_bitmap_async()
        engine = OcrEngine.try_create_from_user_profile_languages()
        if engine is None:
            raise BarcodeError('Windows OCR has no language installed.')
        result = await engine.recognize_async(bitmap)
        lines = []
        for line in result.lines:
            if not line.words:
                continue
            boxes = [{'text': w.text, 'x': round(w.bounding_rect.x / W, 4), 'y': round(w.bounding_rect.y / H, 4),
                      'w': round(w.bounding_rect.width / W, 4), 'h': round(w.bounding_rect.height / H, 4)}
                     for w in line.words]
            lines.append({'text': line.text, 'px': max(w.bounding_rect.height for w in line.words), 'words': boxes})
        return lines

    lines = sorted(asyncio.run(run()), key=lambda ln: -ln['px'])   # worker thread: a fresh event loop is fine
    # The biggest text (usually brand and product name) is what the search uses; mark it for the overlay.
    useful = [ln for ln in lines if words(ln['text'])]
    for ln in useful[:3]:
        ln['key'] = True
    return {'lines': lines, 'width': W, 'height': H}


def ocr_lines(data: bytes) -> list[tuple[str, float]]:
    """(text, letter height in px) for each line, biggest text first."""
    return [(ln['text'], ln['px']) for ln in ocr_words(data)['lines']]


LABEL_SCHEMA = {
    'type': 'object',
    'properties': {
        'brand': {'type': 'string', 'description': 'Brand as printed, e.g. "CeraVe". Empty if not visible.'},
        'name': {'type': 'string', 'description': 'Product name as printed, without the brand.'},
        'category': {'type': 'string', 'enum': ['Cleanser', 'Toner', 'Serum', 'Moisturiser', 'Sunscreen', 'Other']},
        'size': {'type': 'string', 'description': 'Size as printed, e.g. "236 ml". Empty if not visible.'},
        'text': {'type': 'array', 'items': {'type': 'string'}, 'description': 'Other legible lines of label text.'},
    },
    'required': ['brand', 'name', 'category', 'size', 'text'],
    'additionalProperties': False,
}


def claude_read(data: bytes) -> dict:
    """Brand, name, category and size read from the label by Claude vision."""
    import anthropic

    image = _prepare(data, 1568)
    buf = io.BytesIO()
    image.save(buf, 'JPEG', quality=85)
    client = anthropic.Anthropic()
    try:
        response = client.beta.messages.create(
            model=CLAUDE_MODEL,
            max_tokens=2000,
            betas=['server-side-fallback-2026-07-01'],
            fallbacks='default',
            output_config={'effort': 'low', 'format': {'type': 'json_schema', 'schema': LABEL_SCHEMA}},
            messages=[{'role': 'user', 'content': [
                {'type': 'image', 'source': {'type': 'base64', 'media_type': 'image/jpeg',
                                             'data': base64.standard_b64encode(buf.getvalue()).decode()}},
                {'type': 'text', 'text': 'This is a photo of a skincare product. Read its label and give the brand, '
                                         'product name, category and size exactly as printed. Leave a field empty if '
                                         'you cannot read it rather than guessing.'},
            ]}],
        )
    except anthropic.AuthenticationError:
        raise BarcodeError('Claude rejected the API key. Check the key in .anthropic_key.')
    except anthropic.RateLimitError:
        raise BarcodeError('Claude is rate limited right now. Try again shortly, or type the name.')
    except anthropic.APIStatusError as e:
        raise BarcodeError(f'Claude could not read the photo ({e.status_code}).')
    except anthropic.APIConnectionError:
        raise BarcodeError("Can't reach Claude. Check the laptop's internet connection.")
    if response.stop_reason == 'refusal':
        raise BarcodeError('Claude declined to read this photo. Try another photo or type the name.')
    text = next((b.text for b in response.content if b.type == 'text'), '')
    return json.loads(text)


# ---------- searching and ranking ----------

def words(text: str) -> list[str]:
    return [w for w in re.findall(r'[a-z0-9%+]+', (text or '').lower()) if len(w) >= 2 and w not in STOPWORDS]


def search(query: str, page_size: int = 20) -> list[dict]:
    r = requests.get(SEARCH_URL, params={'search_terms': query, 'search_simple': 1, 'action': 'process', 'json': 1,
                                         'page_size': page_size, 'fields': SEARCH_FIELDS},
                     headers=HEADERS, timeout=TIMEOUT_S * 2)
    r.raise_for_status()
    out = []
    for p in r.json().get('products') or []:
        name = p.get('product_name_en') or p.get('product_name') or p.get('generic_name') or ''
        if not p.get('code') or not name:
            continue
        out.append({'barcode': p['code'], 'brand': (p.get('brands') or '').split(',')[0].strip(), 'name': name.strip(),
                    'size': p.get('quantity') or None, 'image_url': p.get('image_front_small_url') or None})
    return out


def _seen(word: str, label_words: set[str]) -> bool:
    if word in label_words:
        return True
    # OCR misreads letters ("CeraVe" -> "CeraVc"); accept close matches for longer words
    return len(word) >= 4 and any(SequenceMatcher(None, word, w).ratio() >= 0.8 for w in label_words if len(w) >= 3)


def score(candidate: dict, label_words: set[str], brand: str = '') -> float:
    # Bilingual names ("Moisturising Lotion / Loción Hidratante") are scored on their best-matching half.
    found = 0.0
    for part in candidate['name'].split(' / '):
        cand = words(f"{candidate['brand']} {part}")
        if cand:
            found = max(found, sum(_seen(w, label_words) for w in cand) / len(cand))
    if not found:
        return 0.0
    brand_bonus = 0.25 if brand and candidate['brand'] and words(brand)[:1] == words(candidate['brand'])[:1] else 0
    return round(min(1.0, found + brand_bonus), 3)


def queries_from(read: dict) -> list[str]:
    """Search phrases to try, most specific first."""
    qs = []
    if read.get('brand') or read.get('name'):
        qs.append(f"{read.get('brand', '')} {read.get('name', '')}".strip())
        if read.get('name'):
            qs.append(read['name'])
    big = [t for t, _ in read.get('lines', []) if words(t)]
    if big:
        qs.append(' '.join(big[:2]))
        qs.append(' '.join(big[:4]))
    seen, out = set(), []
    for q in qs:
        q = ' '.join(words(q))[:80]
        if q and q not in seen:
            seen.add(q)
            out.append(q)
    return out[:4]


def rank(results: list[list[dict]], label_words: set[str], brand: str = '') -> list[dict]:
    by_code = {}
    for found in results:
        for c in found:
            by_code.setdefault(c['barcode'], c)
    ranked = sorted(({**c, 'score': score(c, label_words, brand)} for c in by_code.values()),
                    key=lambda c: -c['score'])
    return [c for c in ranked if c['score'] > 0][:MAX_MATCHES]


CONFIDENT = 0.75     # best match below this: the app offers adding the product from the label first


def identify(data: bytes, hint: list[str] | None = None, barcode: str | None = None) -> dict:
    """One photo, barcode or not. If it shows a barcode that a database knows, that is the answer
    ({'barcode': code}; the phone then looks it up). Otherwise the label is read.
    hint: the steady text the live viewfinder showed when the photo was taken; it is searched first."""
    from app import lookup as product_lookup
    try:
        code = product_lookup.decode_image(data)
    except BarcodeError:
        code = None
    code = code or barcode                                  # seen in the live view
    if code:
        try:
            known = product_lookup.lookup(code)['found']
        except Exception:
            known = False
        if known:
            return {'barcode': code}
    which = reader()
    read = None
    if which == 'claude':
        try:
            r = claude_read(data)
            read = {'reader': 'claude', 'brand': r['brand'], 'name': r['name'], 'category': r['category'],
                    'size': r['size'], 'lines': [(t, 0) for t in r['text']]}
        except BarcodeError:
            if (os.environ.get('SKINCARE_LABEL_READER') or 'auto').lower() != 'auto':
                raise
            log.warning('Claude vision failed; falling back to Windows OCR', exc_info=True)
    if read is None:
        lines = ocr_lines(data)
        read = {'reader': 'ocr', 'brand': '', 'name': '', 'category': None, 'size': '', 'lines': lines}
    if hint:
        seen = [h.strip() for h in hint if h.strip()][:4]
        read['lines'] = [(h, 1e6 - i) for i, h in enumerate(seen)] + [ln for ln in read['lines'] if ln[0] not in seen]
    lines = [t for t, _ in read['lines']]
    from app import obf_index
    from app.lookup import guess_category, with_dose
    if read['brand'] or read['name']:                       # Claude already separated brand and name
        parsed = {'brand': read['brand'], 'name': read['name']}
    else:
        seen = [h.strip() for h in hint if h.strip()][:4] if hint else []
        parsed = obf_index.parse_label(seen + [t for t in lines if t not in seen])
    if parsed['brand'] and parsed['name']:
        key_lines = [parsed['brand'], parsed['name']]
        first = ' '.join(words(' '.join(key_lines)))[:80]
        queries = [first] + [q for q in queries_from(read) if q != first][:1]
    else:                                                   # brand not recognised: use the biggest text
        key_lines = [t for t in lines if words(t)][:3]
        queries = queries_from(read)
    online = _search_all(queries)
    # Closest match against the local copy of the catalogue (typo-tolerant), with the live search's results
    # scored the same way; if there is no local copy, only the live results are ranked.
    matches = obf_index.match(key_lines + lines, key_lines, extra=online)
    suggested = None
    if parsed['name']:
        suggested = with_dose({'brand': parsed['brand'], 'name': parsed['name'], 'size': read['size'] or None,
                               'category': read['category'] or _category(parsed['name'], lines)})
    if suggested and code:
        suggested['barcode'] = code                         # barcode not in any database: keep it with the product
    return {'read': _public(read), 'queries': queries, 'matches': matches, 'suggested': suggested, 'unknown_barcode': code,
            'confident': bool(matches) and matches[0]['score'] >= CONFIDENT}


def _category(name: str, lines: list[str]) -> str:
    """Product type from the product name; only if that says nothing, from the rest of the label."""
    from app.lookup import guess_category
    found = guess_category(name)
    return found if found != 'Other' else guess_category(' '.join(lines))


def _search_all(queries: list[str]) -> list[dict]:
    if not queries:
        return []
    def safe(q):
        try:
            return search(q)
        except (requests.RequestException, ValueError):
            return []
    with ThreadPoolExecutor(max_workers=len(queries)) as pool:
        return [c for found in pool.map(safe, queries) for c in found]


def _public(read: dict) -> dict:
    return {'reader': read['reader'], 'brand': read['brand'], 'name': read['name'], 'category': read['category'],
            'size': read['size'], 'lines': [t for t, _ in read['lines']][:12]}


def search_by_name(q: str) -> list[dict]:
    from app import obf_index
    q = q.strip()[:120]
    if not words(q):
        return []
    return obf_index.match([q], [q], extra=_search_all([' '.join(words(q))[:80]]))
