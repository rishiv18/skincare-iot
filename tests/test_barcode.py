import io

import pytest

from app import lookup

OBF_CERAVE = {
    'status': 1,
    'product': {'brands': 'CeraVe', 'product_name': '', 'generic_name': 'Hydrating Cleanser',
                'categories_tags': ['nl:beauty', 'nl:gezichtsreiniging'], 'quantity': '236 ml',
                'ingredients_text': 'aqua/water, glycerin, ceramide np',
                'image_front_url': 'https://images.example/front.jpg', 'periods_after_opening_tags': ['en:12-months']},
}


class FakeResponse:
    def __init__(self, status, body):
        self.status_code = status
        self._body = body

    def json(self):
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise lookup.requests.HTTPError(str(self.status_code))


@pytest.fixture
def web(monkeypatch):
    """Route requests.get by URL to canned answers; records what was called."""
    answers, calls = {}, []

    def fake_get(url, params=None, headers=None, timeout=None):
        calls.append(url)
        for key, resp in answers.items():
            if key in url:
                if isinstance(resp, Exception):
                    raise resp
                return resp
        return FakeResponse(404, {})
    monkeypatch.setattr(lookup.requests, 'get', fake_get)
    return answers, calls


def test_category_guess_handles_dutch_tags_and_names():
    assert lookup.guess_category('Hydrating Cleanser') == 'Cleanser'
    assert lookup.guess_category('', 'gezichtsreiniging') == 'Cleanser'
    assert lookup.guess_category('Ultra Light Fluid SPF50') == 'Sunscreen'
    assert lookup.guess_category('Niacinamide 10% + Zinc 1%', 'serums') == 'Serum'
    assert lookup.guess_category('Moisturising Lotion') == 'Moisturiser'
    assert lookup.guess_category('Dry Shampoo') == 'Other'


def test_open_beauty_facts_result_is_mapped_with_a_typical_dose(web):
    answers, _ = web
    answers['openbeautyfacts'] = FakeResponse(200, OBF_CERAVE)
    r = lookup.lookup('3337875597180')
    p = r['product']
    assert r['found'] and p['source'] == 'openbeautyfacts'
    assert (p['brand'], p['name'], p['category'], p['size']) == ('CeraVe', 'Hydrating Cleanser', 'Cleanser', '236 ml')
    assert p['ingredients'].startswith('aqua/water')
    assert p['period_after_opening'] == '12 months'
    assert p['dose_g'] == 1.0 and 'pump' in p['dose_note']


def test_falls_back_to_upcitemdb_then_to_manual(web):
    answers, calls = web
    answers['openbeautyfacts'] = FakeResponse(200, {'status': 0})
    answers['upcitemdb'] = FakeResponse(200, {'items': [{'title': 'The Ordinary Niacinamide 10% + Zinc 1% Serum',
                                                         'brand': 'The Ordinary', 'images': ['https://x/y.jpg']}]})
    p = lookup.lookup('769915190311')['product']
    assert (p['brand'], p['name'], p['category'], p['source']) == \
        ('The Ordinary', 'Niacinamide 10% + Zinc 1% Serum', 'Serum', 'upcitemdb')
    answers['upcitemdb'] = lookup.requests.ConnectionError('offline')
    r = lookup.lookup('769915190311')
    assert not r['found'] and r['product']['barcode'] == '769915190311'
    assert r['tried'] == ['openbeautyfacts', 'upcitemdb (unreachable)']


def test_barcode_route_prefers_a_product_already_saved(client, web):
    answers, calls = web
    p = client.post('/api/products', json={'name': 'Hydrating Cleanser', 'barcode': '3337875597180'}).json()
    r = client.get('/api/barcode/3337875597180').json()
    assert r['found'] and r['existing']['id'] == p['id']
    assert calls == []          # no internet lookup needed


def test_lookup_then_save_keeps_all_details(client, web):
    answers, _ = web
    answers['openbeautyfacts'] = FakeResponse(200, OBF_CERAVE)
    found = client.get('/api/barcode/3337-8755-97180').json()['product']    # dashes/spaces are ignored
    saved = client.post('/api/products', json=found)
    assert saved.status_code == 200, saved.text
    row = saved.json()
    assert row['source'] == 'openbeautyfacts' and row['retrieved_at']
    assert row['dose_g'] == 1.0 and row['ingredients'].startswith('aqua') and row['barcode'] == '3337875597180'


def test_bad_barcode_is_rejected(client):
    assert client.get('/api/barcode/12ab').status_code == 422


def test_decode_reads_an_ean13_from_a_photo(client):
    import zxingcpp
    from PIL import Image
    img = Image.fromarray(zxingcpp.write_barcode(zxingcpp.BarcodeFormat.EAN13, '3337875597180', width=600, height=200))
    photo = Image.new('L', (1200, 900), 255)      # barcode in the middle of a bigger, rotated "photo"
    photo.paste(img, (300, 350))
    buf = io.BytesIO()
    photo.rotate(90, expand=True).save(buf, 'JPEG', quality=85)
    r = client.post('/api/barcode/decode', content=buf.getvalue(), headers={'Content-Type': 'image/jpeg'})
    assert r.status_code == 200, r.text
    assert r.json() == {'barcode': '3337875597180'}


def test_decode_without_a_barcode_says_so(client):
    from PIL import Image
    buf = io.BytesIO()
    Image.new('L', (400, 300), 200).save(buf, 'PNG')
    r = client.post('/api/barcode/decode', content=buf.getvalue(), headers={'Content-Type': 'image/png'})
    assert r.status_code == 422 and 'No barcode' in r.json()['detail']
