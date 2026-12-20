import io

import pytest

from app import label



@pytest.fixture(autouse=True)
def no_local_catalogue(tmp_path, monkeypatch):
    """Tests here use only the (faked) live search, not the downloaded catalogue in data/."""
    from app import obf_index
    monkeypatch.setattr(obf_index, 'INDEX', tmp_path / 'none.json.gz')
    obf_index.load.cache_clear()
    yield
    obf_index.load.cache_clear()


def label_photo(lines):
    from PIL import Image, ImageDraw, ImageFont
    img = Image.new('RGB', (1000, 160 + 90 * len(lines)), 'white')
    d = ImageDraw.Draw(img)
    y = 40
    for text, size in lines:
        d.text((50, y), text, fill='black', font=ImageFont.truetype('arialbd.ttf', size))
        y += size + 40
    buf = io.BytesIO()
    img.save(buf, 'JPEG', quality=90)
    return buf.getvalue()


def test_windows_ocr_reads_a_label_biggest_text_first():
    lines = label.ocr_lines(label_photo([('with ceramides', 32), ('CeraVe', 80), ('MOISTURISING LOTION', 48)]))
    assert [t for t, _ in lines][:2] == ['CeraVe', 'MOISTURISING LOTION']


def test_scoring_tolerates_ocr_misreads_and_prefers_the_brand():
    label_words = set(label.words('CeraVc MOISTURISING LOTION for dry to very dry skin 236ml'))
    right = {'brand': 'CeraVe', 'name': 'Moisturising Lotion'}
    other = {'brand': 'Nivea', 'name': 'Body Lotion'}
    assert label.score(right, label_words) > label.score(other, label_words)
    assert label.score(right, label_words) == 1.0


def test_identify_reads_searches_and_ranks(monkeypatch):
    monkeypatch.setenv('SKINCARE_LABEL_READER', 'ocr')
    monkeypatch.setattr(label, 'ocr_lines', lambda data: [('CeraVe', 80), ('MOISTURISING LOTION', 48),
                                                          ('for dry to very dry skin', 30)])
    queries = []

    def fake_search(q, page_size=20):
        queries.append(q)
        return [{'barcode': '3337875597210', 'brand': 'CeraVe', 'name': 'Moisturising Lotion', 'size': '236 ml',
                 'image_url': None},
                {'barcode': '3337875840620', 'brand': 'CeraVe', 'name': 'Facial Moisturising Lotion AM SPF 30',
                 'size': None, 'image_url': None},
                {'barcode': '4005900', 'brand': 'Nivea', 'name': 'Soft Creme', 'size': None, 'image_url': None}]
    monkeypatch.setattr(label, 'search', fake_search)
    r = label.identify(b'photo')
    assert r['read']['reader'] == 'ocr' and r['read']['lines'][0] == 'CeraVe'
    assert queries and queries[0] == 'cerave moisturising lotion'
    assert [m['barcode'] for m in r['matches']][:2] == ['3337875597210', '3337875840620']
    assert all(m['barcode'] != '4005900' for m in r['matches'])     # nothing in common with the label


def test_claude_reading_is_used_when_configured(monkeypatch):
    monkeypatch.setenv('SKINCARE_LABEL_READER', 'claude')
    monkeypatch.setattr(label, 'claude_read', lambda data: {'brand': 'The Ordinary', 'name': 'Niacinamide 10% + Zinc 1%',
                                                            'category': 'Serum', 'size': '30ml', 'text': []})
    monkeypatch.setattr(label, 'search', lambda q, page_size=20: [
        {'barcode': '769915190311', 'brand': 'The Ordinary', 'name': 'Niacinamide 10% + Zinc 1%', 'size': None,
         'image_url': None}])
    r = label.identify(b'photo')
    assert r['read']['reader'] == 'claude' and r['read']['category'] == 'Serum'
    assert r['matches'][0]['barcode'] == '769915190311' and r['matches'][0]['score'] == 1.0


def test_label_route_reports_unreadable_photo(client, monkeypatch):
    monkeypatch.setenv('SKINCARE_LABEL_READER', 'ocr')
    r = client.post('/api/label/identify', content=b'not an image', headers={'Content-Type': 'image/jpeg'})
    assert r.status_code == 422 and 'photo' in r.json()['detail']


def test_existing_product_is_filled_in_from_a_lookup_without_marking_user_edits(client):
    p = client.post('/api/products', json={'name': 'Moisturising lotion', 'brand': 'CeraVe'}).json()
    client.patch(f"/api/products/{p['id']}", json={'category': 'Moisturiser'})       # a real user edit
    r = client.patch(f"/api/products/{p['id']}", json={
        'from_lookup': True, 'barcode': '3337875597210', 'ingredients': 'aqua, glycerin', 'dose_g': 0.8,
        'source': 'openbeautyfacts', 'source_url': 'https://world.openbeautyfacts.org/product/3337875597210'})
    assert r.status_code == 200, r.text
    row = r.json()
    assert row['barcode'] == '3337875597210' and row['ingredients'] == 'aqua, glycerin'
    assert row['source'] == 'openbeautyfacts' and row['retrieved_at']
    assert row['user_overrides'] == '["category"]'


def test_live_ocr_route_returns_word_boxes_and_marks_the_big_text(client):
    photo = label_photo([('CeraVe', 80), ('HYDRATING CLEANSER', 48), ('normal to dry skin', 28)])
    r = client.post('/api/label/ocr', content=photo, headers={'Content-Type': 'image/jpeg'})
    assert r.status_code == 200, r.text
    lines = r.json()['lines']
    assert lines[0]['text'] == 'CeraVe' and lines[0]['key']
    w = lines[0]['words'][0]
    assert 0 < w['x'] < 0.5 and 0 < w['y'] < 0.5 and 0 < w['w'] < 1 and 0 < w['h'] < 1


def test_text_seen_in_the_viewfinder_is_searched_first(monkeypatch):
    monkeypatch.setenv('SKINCARE_LABEL_READER', 'ocr')
    monkeypatch.setattr(label, 'ocr_lines', lambda data: [('Dermatologist developed', 60), ('CeraVc', 50)])
    queries = []
    monkeypatch.setattr(label, 'search', lambda q, page_size=20: queries.append(q) or [])
    label.identify(b'photo', hint=['CeraVe', 'HYDRATING CLEANSER'])
    assert queries[0] == 'cerave hydrating cleanser'


def test_label_suggestion_takes_its_type_from_the_product_name(monkeypatch):
    monkeypatch.setenv('SKINCARE_LABEL_READER', 'ocr')
    monkeypatch.setattr(label, 'ocr_lines', lambda data: [('Niacinamide 10% + Zinc 1%', 60), ('gentle cleanser', 20)])
    monkeypatch.setattr(label, 'search', lambda q, page_size=20: [])
    r = label.identify(b'photo')
    assert r['suggested']['name'] == 'Niacinamide 10% + Zinc 1%'
    assert r['suggested']['category'] == 'Serum' and r['suggested']['dose_g'] == 0.3
    assert r['confident'] is False


def test_claude_failure_falls_back_to_windows_ocr(monkeypatch):
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-test')
    monkeypatch.delenv('SKINCARE_LABEL_READER', raising=False)

    def broken(data):
        raise label.BarcodeError('Claude rejected the API key.')
    monkeypatch.setattr(label, 'claude_read', broken)
    monkeypatch.setattr(label, 'ocr_lines', lambda data: [('CeraVe', 80), ('HYDRATING CLEANSER', 48)])
    monkeypatch.setattr(label, 'search', lambda q, page_size=20: [])
    assert label.identify(b'photo')['read']['reader'] == 'ocr'


def barcode_photo(code='3337875597180'):
    import zxingcpp
    from PIL import Image
    img = Image.fromarray(zxingcpp.write_barcode(zxingcpp.BarcodeFormat.EAN13, code, width=600, height=200))
    canvas = Image.new('RGB', (900, 500), 'white')
    canvas.paste(img.convert('RGB'), (150, 150))
    buf = io.BytesIO()
    canvas.save(buf, 'PNG')
    return buf.getvalue()


def test_one_photo_with_a_known_barcode_is_looked_up_by_barcode(monkeypatch):
    from app import lookup
    monkeypatch.setattr(lookup, 'lookup', lambda code: {'found': True, 'product': {}, 'tried': []})
    monkeypatch.setattr(label, 'ocr_lines', lambda data: pytest.fail('label should not be read'))
    assert label.identify(barcode_photo()) == {'barcode': '3337875597180'}


def test_unknown_barcode_falls_back_to_reading_the_label_and_keeps_the_barcode(monkeypatch):
    from app import lookup
    monkeypatch.setenv('SKINCARE_LABEL_READER', 'ocr')
    monkeypatch.setattr(lookup, 'lookup', lambda code: {'found': False, 'product': {}, 'tried': []})
    monkeypatch.setattr(label, 'ocr_lines', lambda data: [('Niacinamide 10% + Zinc 1%', 60)])
    monkeypatch.setattr(label, 'search', lambda q, page_size=20: [])
    r = label.identify(barcode_photo())
    assert r['unknown_barcode'] == '3337875597180' and r['suggested']['barcode'] == '3337875597180'


def test_live_frame_reports_a_visible_barcode(client):
    r = client.post('/api/label/ocr', content=barcode_photo(), headers={'Content-Type': 'image/png'})
    assert r.status_code == 200 and r.json()['barcode'] == '3337875597180'


def test_barcode_seen_in_the_live_view_is_used_if_the_photo_misses_it(client, monkeypatch):
    from app import lookup
    monkeypatch.setattr(lookup, 'lookup', lambda code: {'found': True, 'product': {}, 'tried': []})
    photo = label_photo([('CeraVe', 80)])                          # no barcode in the photo itself
    r = client.post('/api/label/identify?barcode=3337875597180', content=photo, headers={'Content-Type': 'image/jpeg'})
    assert r.json() == {'barcode': '3337875597180'}
