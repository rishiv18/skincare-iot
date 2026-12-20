"""Web auto-complete (Claude is faked) and product picture storage."""
import io
import json
from types import SimpleNamespace

import pytest
from PIL import Image

from app import enrich


def jpeg():
    buf = io.BytesIO()
    Image.new('RGB', (1200, 900), 'white').save(buf, 'JPEG')
    return buf.getvalue()


@pytest.fixture
def photos(tmp_path, monkeypatch):
    monkeypatch.setattr(enrich, 'PHOTOS', tmp_path)
    return tmp_path


def fake_claude(monkeypatch, answer, stops=('end_turn',)):
    calls = []
    stops = list(stops)

    class Messages:
        def create(self, **kw):
            calls.append(kw)
            stop = stops.pop(0)
            content = [SimpleNamespace(type='text', text=json.dumps(answer))] if stop == 'end_turn' else []
            return SimpleNamespace(stop_reason=stop, content=content, container=None)

    import anthropic
    monkeypatch.setattr(anthropic, 'Anthropic', lambda: SimpleNamespace(messages=Messages()))
    monkeypatch.setenv('ANTHROPIC_API_KEY', 'sk-test')
    return calls


ANSWER = {'found': True, 'name': 'Niacinamide 10% + Zinc 1%', 'brand': 'The Ordinary', 'category': 'Serum',
          'size': '30 ml', 'ingredients': 'Aqua (Water), Niacinamide, Zinc PCA', 'how_to_use': 'Apply a few drops.',
          'dose_g': None, 'period_after_opening': '', 'image_url': 'https://example.com/p.png',
          'sources': ['https://theordinary.com/niacinamide']}


def test_web_details_are_returned_with_sources_and_a_local_picture(monkeypatch, photos):
    calls = fake_claude(monkeypatch, ANSWER, stops=['pause_turn', 'end_turn'])     # one paused turn resumed
    monkeypatch.setattr(enrich, 'fetch_photo', lambda url: '/static/product_photos/x.jpg')
    r = enrich.enrich('The Ordinary', 'Niacinamide 10% + Zinc 1%')
    assert len(calls) == 2 and calls[0]['tools'][0]['type'] == 'web_search_20260318'
    assert r['found'] and r['category'] == 'Serum' and r['ingredients'].startswith('Aqua')
    assert r['dose_note'] == 'Apply a few drops.' and r['dose_g'] == 0.3      # typical serum dose filled in
    assert r['image_url'] == '/static/product_photos/x.jpg'
    assert r['source_url'] == 'https://theordinary.com/niacinamide'
    assert 'period_after_opening' not in r                                    # empty fields are left out


def test_product_not_found_is_reported_not_invented(monkeypatch):
    fake_claude(monkeypatch, {**ANSWER, 'found': False})
    assert enrich.enrich('Brand', 'Unknown thing') == {'found': False, 'sources': ['https://theordinary.com/niacinamide']}


def test_no_api_key_gives_a_clear_message(monkeypatch):
    monkeypatch.delenv('ANTHROPIC_API_KEY', raising=False)
    with pytest.raises(enrich.BarcodeError, match='API key'):
        enrich.enrich('The Ordinary', 'Niacinamide')


def test_bottle_photo_is_stored_small(client, photos):
    r = client.post('/api/photos', content=jpeg(), headers={'Content-Type': 'image/jpeg'})
    assert r.status_code == 200
    url = r.json()['image_url']
    assert url.startswith('/static/product_photos/')
    saved = Image.open(photos / url.rsplit('/', 1)[1])
    assert max(saved.size) == 800


def test_product_with_web_details_and_own_photo_can_be_saved(client, photos):
    url = client.post('/api/photos', content=jpeg(), headers={'Content-Type': 'image/jpeg'}).json()['image_url']
    r = client.post('/api/products', json={'name': 'Niacinamide 10% + Zinc 1%', 'brand': 'The Ordinary',
                                           'category': 'Serum', 'ingredients': 'Aqua, Niacinamide', 'image_url': url,
                                           'source': 'web', 'source_url': 'https://theordinary.com/x'})
    assert r.status_code in (200, 201), r.text
