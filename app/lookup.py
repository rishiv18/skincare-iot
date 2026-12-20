"""Barcode setup: decode a photo of a barcode, then look the product up.

Order: this database (a product already saved with that barcode), Open Beauty Facts (ingredients,
category, size), then UPCitemdb's free trial API (name and brand only). Nothing is saved here:
the phone shows the result, the user corrects it, and then it is saved as a normal product.
"""
import io
import re

import requests

TIMEOUT_S = 8
HEADERS = {'User-Agent': 'SkincareDock/0.1 (student IoT coursework prototype)'}
OBF_URL = 'https://world.openbeautyfacts.org/api/v2/product/{code}.json'
OBF_FIELDS = ('product_name,product_name_en,generic_name,generic_name_en,brands,categories_tags,quantity,'
              'ingredients_text_en,ingredients_text,image_front_url,periods_after_opening_tags')
UPC_URL = 'https://api.upcitemdb.com/prod/trial/lookup'

# Typical amount per application, in grams. There is no dose in either database, so these are
# starting points the user edits; the load cell then measures what is really used.
TYPICAL_DOSE = {
    'Cleanser': (1.0, 'About 1 g (one pump or a hazelnut-sized amount) for the face.'),
    'Toner': (1.0, 'About 1 ml (1 g) on a pad or the palms.'),
    'Serum': (0.3, 'About 3 to 4 drops (0.3 g) for the face.'),
    'Moisturiser': (0.8, 'About 0.8 g (a large pea or small almond-sized amount) for the face and neck.'),
    'Sunscreen': (1.2, 'About 1.2 g for the face (the 2 mg/cm² used in SPF testing; roughly two finger-lengths).'),
}

# Category keywords. Open Beauty Facts tags are often in Dutch, French or German, so match several languages.
CATEGORY_WORDS = [
    ('Sunscreen', ('sunscreen', 'sun-cream', 'sun cream', 'spf', 'solaire', 'zonnebrand', 'sonnen', 'sun-protection')),
    ('Cleanser', ('cleans', 'wash', 'foam', 'micellar', 'reinig', 'nettoy', 'démaquill', 'demaquill', 'lavant')),
    ('Toner', ('toner', 'tonic', 'tonique', 'gesichtswasser', 'lotion tonique', 'essence', 'mist')),
    ('Serum', ('serum', 'sérum', 'ampoule', 'booster', 'concentrate', 'niacinamide', 'retinol', 'retinal',
               'hyaluronic', 'ascorbic', 'peptide', 'azelaic', 'squalane', 'drops')),
    ('Moisturiser', ('moistur', 'hydrat', 'cream', 'crème', 'creme', 'lotion', 'balm', 'gel-cream', 'feucht',
                     'dagcrème', 'nachtcrème', 'emulsion')),
]


class BarcodeError(Exception):
    pass


def normalize_barcode(code: str) -> str:
    digits = re.sub(r'\D', '', code or '')
    if not 6 <= len(digits) <= 14:
        raise BarcodeError('A barcode has 6 to 14 digits.')
    return digits


def decode_image(data: bytes) -> str | None:
    """The first product barcode (EAN/UPC) found in a photo, or None."""
    import zxingcpp
    from PIL import Image, ImageOps

    try:
        image = ImageOps.exif_transpose(Image.open(io.BytesIO(data))).convert('L')
    except Exception as e:
        raise BarcodeError(f'Could not read the photo: {e}')
    image.thumbnail((1600, 1600))       # phone photos are large; this is plenty for a barcode
    formats = zxingcpp.BarcodeFormat.EAN13 | zxingcpp.BarcodeFormat.EAN8 | zxingcpp.BarcodeFormat.UPCA \
        | zxingcpp.BarcodeFormat.UPCE
    for candidate in (image, ImageOps.autocontrast(image)):
        for result in zxingcpp.read_barcodes(candidate, formats=formats, try_rotate=True):
            if result.valid and result.text:
                return result.text
    return None


def guess_category(*texts: str) -> str:
    blob = ' '.join(t for t in texts if t).lower()
    for category, words in CATEGORY_WORDS:
        if any(w in blob for w in words):
            return category
    return 'Other'


def with_dose(item: dict) -> dict:
    grams, note = TYPICAL_DOSE.get(item['category'], (None, None))
    item.setdefault('dose_g', grams)
    item.setdefault('dose_note', note)
    return item


def from_obf(code: str) -> dict | None:
    r = requests.get(OBF_URL.format(code=code), params={'fields': OBF_FIELDS}, headers=HEADERS, timeout=TIMEOUT_S)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    body = r.json()
    p = body.get('product') or {}
    if body.get('status') != 1 or not p:
        return None
    name = p.get('product_name_en') or p.get('product_name') or p.get('generic_name_en') or p.get('generic_name') or ''
    generic = p.get('generic_name_en') or p.get('generic_name') or ''
    tags = ' '.join(t.split(':', 1)[-1].replace('-', ' ') for t in p.get('categories_tags') or [])
    pao = (p.get('periods_after_opening_tags') or [None])[0]
    brand = (p.get('brands') or '').split(',')[0].strip()
    return with_dose({
        'barcode': code,
        'name': name.strip() or generic.strip(),
        'brand': brand,
        'category': guess_category(name, generic, tags),
        'size': p.get('quantity') or None,
        'ingredients': (p.get('ingredients_text_en') or p.get('ingredients_text') or '').strip() or None,
        'image_url': p.get('image_front_url') or None,
        'period_after_opening': pao.split(':', 1)[-1].replace('-', ' ') if pao else None,
        'source': 'openbeautyfacts',
        'source_url': f'https://world.openbeautyfacts.org/product/{code}',
    })


def from_upcitemdb(code: str) -> dict | None:
    r = requests.get(UPC_URL, params={'upc': code}, headers=HEADERS, timeout=TIMEOUT_S)
    if r.status_code != 200:
        return None
    items = r.json().get('items') or []
    if not items:
        return None
    it = items[0]
    title = it.get('title') or ''
    brand = it.get('brand') or ''
    if brand and title.lower().startswith(brand.lower()):
        title = title[len(brand):].strip(' -,')
    return with_dose({
        'barcode': code,
        'name': title,
        'brand': brand,
        'category': guess_category(title, it.get('category') or '', it.get('description') or ''),
        'size': it.get('size') or None,
        'ingredients': None,
        'image_url': (it.get('images') or [None])[0],
        'period_after_opening': None,
        'source': 'upcitemdb',
        'source_url': None,
    })


def lookup(code: str) -> dict:
    """{'found': bool, 'product': dict | None, 'tried': [...]}. Network errors count as 'not found here'."""
    tried = []
    for name, fn in (('openbeautyfacts', from_obf), ('upcitemdb', from_upcitemdb)):
        try:
            item = fn(code)
        except (requests.RequestException, ValueError):
            item = None
            name += ' (unreachable)'
        tried.append(name)
        if item and item['name']:
            return {'found': True, 'product': item, 'tried': tried}
    return {'found': False, 'product': with_dose({'barcode': code, 'name': '', 'brand': '', 'category': 'Other',
                                                  'size': None, 'ingredients': None, 'image_url': None,
                                                  'period_after_opening': None, 'source': 'user',
                                                  'source_url': None}),
            'tried': tried}
