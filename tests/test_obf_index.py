"""Closest-match lookup against a small stand-in for the Open Beauty Facts catalogue."""
import csv
import gzip

import pytest

from app import obf_index

ROWS = [
    # code, brands_en, product_name, quantity, image  (includes the export's real-world mess)
    ('3337875597180', 'CeraVe', 'Hydrating Cleanser', '236ml', 'img1'),
    ('3337875597197', 'CeraVe', 'Foaming Cleanser', '236ml', 'img2'),
    ('3337875597210', 'CeraVe', 'Moisturising Lotion / Loción Hidratante', '236ml', 'img3'),
    ('1111111111111', 'cerav', 'Moisturising Cream', None, None),          # misspelt brand entry
    ('2222222222222', '', 'cerave', None, None),                            # junk entry
    ('3333333333333', 'Tatcha', 'Cleanser', None, None),
    ('4005900325846', 'Nivea', 'Refreshingly Soft Moisturising Cream', '200 ml', 'img4'),
    ('4005800000000', 'NIVEA', 'Creme', '75ml', 'img5'),
    ('3337872411083', 'Alani', 'Effaclar Purifying Foaming Gel Cleanser', None, None),   # wrong brand in data
    ('3337875920742', 'La Roche-Posay', 'Effaclar Duo+', '40ml', 'img6'),
    ('769915190700', 'The Ordinary', 'Retinol 1% in Squalane', '30ml', 'img7'),
    ('769915190800', 'The Ordinary', 'Hyaluronic Acid 2% + B5', '30ml', 'img8'),
    ('769915190900', 'ordinary', 'Retinol 1% in Squalane', None, None),
]


@pytest.fixture
def catalogue(tmp_path, monkeypatch):
    export = tmp_path / 'export.csv.gz'
    with gzip.open(export, 'wt', encoding='utf-8', newline='') as f:
        w = csv.writer(f, delimiter='\t')
        w.writerow(['code', 'brands_en', 'product_name', 'quantity', 'image_small_url'])
        w.writerows(ROWS)
    monkeypatch.setattr(obf_index, 'INDEX', tmp_path / 'index.json.gz')
    assert obf_index.build_index(export, tmp_path / 'index.json.gz') == len(ROWS)
    yield
    obf_index.load.cache_clear()


def top(lines, key=None):
    m = obf_index.match(lines, key)
    return m[0]['barcode'] if m else None


@pytest.mark.parametrize('lines, expected', [
    (['CeraVe', 'HYDRATING CLEANSER'], '3337875597180'),              # clean reading
    (['CeraVc', 'HYDRATNG CLEANSER', 'normal to dry skin'], '3337875597180'),   # brand and name misread
    (['CeraVe', 'MOISTURISNG LOTON'], '3337875597210'),               # two typos, bilingual name
    (['Nlvea', 'Creme'], '4005800000000'),
    (['NIVEA', 'Soft', 'refreshingly soft moisturising cream'], '4005900325846'),   # extra words
    (['Hydrating Cleanser'], '3337875597180'),                         # brand not visible
])
def test_noisy_label_text_finds_the_product(catalogue, lines, expected):
    assert top(lines) == expected


def test_missing_word_still_prefers_the_brand_on_the_label(catalogue):
    m = obf_index.match(['CeraVe', 'CLEANSER'])
    assert {c['brand'] for c in m[:2]} == {'CeraVe'}
    assert {c['barcode'] for c in m[:2]} == {'3337875597180', '3337875597197'}


def test_wrong_brand_in_the_data_does_not_hide_the_product(catalogue):
    codes = [c['barcode'] for c in obf_index.match(['La Roche-Posay', 'Effaclar', 'Purifying Foaming Gel'])]
    assert '3337872411083' in codes[:3]


def test_nothing_readable_gives_no_matches(catalogue):
    assert obf_index.match(['%%', '12']) == []


def test_label_text_is_split_into_brand_and_product_name(catalogue):
    # The Ordinary's label: small "The" above a big "Ordinary.", then the product name, then small print
    p = obf_index.parse_label(['Ordinary.', 'Niacinamide 10% • Zinc 1%', 'Niacinamide Vitamin and', 'The'])
    assert p['brand'] == 'The Ordinary' and p['name'] == 'Niacinamide 10% + Zinc 1%'
    p = obf_index.parse_label(['CeraVc', 'HYDRATING CLEANSER'])          # misread brand, common spelling wins
    assert p['brand'] == 'CeraVe' and p['name'] == 'HYDRATING CLEANSER'


def test_product_missing_from_the_catalogue_is_not_offered_confidently(catalogue):
    m = obf_index.match(['The Ordinary', 'Niacinamide 10% + Zinc 1%'], ['The Ordinary', 'Niacinamide 10% + Zinc 1%'])
    assert not m or m[0]['score'] < 0.75
