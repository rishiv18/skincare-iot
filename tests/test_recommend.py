"""Automatic routine selection rules (app/recommend.py)."""
from datetime import timedelta

import pytest

from app import clock, recommend
from app.db import connect, init_db

MILD = {'outdoor': {'temperature_c': 15, 'humidity': 60}, 'indoor': {'temperature_c': 21, 'humidity': 50},
        'uv_index': 4}


@pytest.fixture
def conn(tmp_path):
    path = str(tmp_path / 'r.db')
    init_db(path)
    c = connect(path)
    yield c
    c.close()


def add(conn, name, category, **extra):
    now = clock.iso(clock.utcnow())
    cols = {'name': name, 'brand': extra.pop('brand', 'Brand'), 'category': category, 'created_at': now, **extra}
    pid = conn.execute(f"INSERT INTO products({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                       list(cols.values())).lastrowid
    return conn.execute('INSERT INTO bottles(product_id, created_at) VALUES (?,?)', (pid, now)).lastrowid


def names(rec):
    return [s['bottle']['name'] for s in rec['steps']]


def used_at(conn, bottle_id, when):
    conn.execute("INSERT INTO sessions(id, routine, local_date, started_at, plan_snapshot, outcome) "
                 "VALUES (?, 'PM', '2026-01-01', ?, '[]', 'complete')", (f's{bottle_id}{when}', when))
    conn.execute("INSERT INTO session_steps(session_id, position, bottle_id, required, status, resolved_at) "
                 "VALUES (?, 0, ?, 1, 'completed', ?)", (f's{bottle_id}{when}', bottle_id, when))


def test_order_and_time_of_day(conn):
    add(conn, 'Daily Moisturising Lotion', 'Moisturiser')
    add(conn, 'Retinol 1% in Squalane', 'Serum')
    add(conn, 'Hydrating Cleanser', 'Cleanser')
    add(conn, 'Anthelios SPF50', 'Sunscreen')
    add(conn, 'Vitamin C Suspension 23%', 'Serum')
    am = recommend.recommend(conn, 'AM', MILD)
    pm = recommend.recommend(conn, 'PM', MILD)
    assert names(am) == ['Hydrating Cleanser', 'Vitamin C Suspension 23%', 'Daily Moisturising Lotion', 'Anthelios SPF50']
    assert names(pm) == ['Hydrating Cleanser', 'Retinol 1% in Squalane', 'Daily Moisturising Lotion']
    out = {o['bottle']['name']: o['reason'] for o in pm['left_out']}
    assert 'morning only' in out['Anthelios SPF50'] and 'morning only' in out['Vitamin C Suspension 23%']
    assert 'sun-sensitive' in {o['bottle']['name']: o['reason'] for o in am['left_out']}['Retinol 1% in Squalane']


def test_clashing_actives_take_turns(conn):
    retinol = add(conn, 'Retinol 0.5%', 'Serum')
    acid = add(conn, 'Glycolic Acid Serum', 'Serum')
    used_at(conn, acid, clock.iso(clock.utcnow() - timedelta(days=4)))     # acid used 4 days ago
    pm = recommend.recommend(conn, 'PM', MILD)
    assert names(pm) == ['Retinol 0.5%']                                    # never used, so its turn
    assert "shouldn't be used together" in pm['left_out'][0]['reason']
    used_at(conn, retinol, clock.iso(clock.utcnow() - timedelta(days=1)))
    assert names(recommend.recommend(conn, 'PM', MILD)) == ['Glycolic Acid Serum']


def test_exfoliant_rests_for_two_days(conn):
    acid = add(conn, 'Salicylic Acid 2% Solution', 'Toner')
    used_at(conn, acid, clock.iso(clock.utcnow() - timedelta(hours=20)))
    pm = recommend.recommend(conn, 'PM', MILD)
    assert pm['steps'] == [] and 'last 2 days' in pm['left_out'][0]['reason']


def test_weather_chooses_the_moisturiser_texture(conn):
    add(conn, 'Oil-Free Gel Moisturiser', 'Moisturiser')
    add(conn, 'Barrier Repair Cream', 'Moisturiser')
    cold = {**MILD, 'outdoor': {'temperature_c': 3, 'humidity': 80}}
    humid = {**MILD, 'outdoor': {'temperature_c': 27, 'humidity': 80}}
    c = recommend.recommend(conn, 'PM', cold)
    assert names(c) == ['Barrier Repair Cream'] and 'cold outside' in c['steps'][0]['reason']
    assert names(recommend.recommend(conn, 'PM', humid)) == ['Oil-Free Gel Moisturiser']


def test_sunscreen_is_optional_on_low_uv_and_required_when_unknown(conn):
    add(conn, 'Daily SPF30', 'Sunscreen')
    assert recommend.recommend(conn, 'AM', {**MILD, 'uv_index': 1})['steps'][0]['required'] == 0
    assert recommend.recommend(conn, 'AM', {**MILD, 'uv_index': None})['steps'][0]['required'] == 1


def test_dose_and_wait_times(conn):
    add(conn, 'Clay Mask', 'Other', time_of_day='PM')
    add(conn, 'Niacinamide 10% + Zinc 1%', 'Serum', dose_g=0.25)
    add(conn, 'Peptide Treatment', 'Serum', dose_note='Apply, then leave to absorb for 2 minutes.')
    steps = {s['bottle']['name']: s for s in recommend.recommend(conn, 'PM', MILD)['steps']}
    # one serum per routine: the never-used ones take turns (both new here, so the first added)
    assert steps['Niacinamide 10% + Zinc 1%']['target_g'] == 0.25 and steps['Niacinamide 10% + Zinc 1%']['timer_seconds'] == 60
    assert 'Peptide Treatment' not in steps
    assert recommend.wait_seconds({'dose_note': 'Apply, then leave to absorb for 2 minutes.'}, 'PM', False)[0] == 120
    assert steps['Clay Mask']['timer_seconds'] == 600 and steps['Clay Mask']['target_g'] is None


def test_other_type_needs_a_time_of_day(conn):
    add(conn, 'Mystery Product', 'Other')
    rec = recommend.recommend(conn, 'AM', MILD)
    assert rec['steps'] == [] and 'Other' in rec['left_out'][0]['reason']


def test_actives_low_in_the_ingredient_list_are_ignored(conn):
    add(conn, 'Daily Lotion', 'Moisturiser',
        ingredients='Aqua, Glycerin, Cetearyl Alcohol, Dimethicone, Niacinamide, Ceramide NP, Ceramide AP, '
                    'Phytosphingosine, Cholesterol, Sodium Lauroyl Lactylate, Carbomer, Lactic Acid')
    assert names(recommend.recommend(conn, 'AM', MILD)) == ['Daily Lotion']


def test_eye_products_are_their_own_step(conn):
    from app import recommend
    for name, cat in [('Face Cream', 'Moisturiser'), ('Advanced Génifique Yeux', 'Moisturiser'), ('Hydrating Serum', 'Serum')]:
        pid = conn.execute("INSERT INTO products(name, brand, category, created_at) VALUES (?, '', ?, '2026-11-01')",
                           (name, cat)).lastrowid
        conn.execute("INSERT INTO bottles(product_id, created_at) VALUES (?, '2026-11-01')", (pid,))
    r = recommend.recommend(conn, 'PM', {'outdoor': None, 'indoor': None, 'uv_index': None})
    steps = [s['bottle']['name'] for s in r['steps']]
    assert steps == ['Hydrating Serum', 'Advanced Génifique Yeux', 'Face Cream']
    assert r['steps'][1]['target_g'] == 0.1 and 'eye care' in r['steps'][1]['reason']


def test_eye_serum_before_eye_cream_and_no_sunscreen_wait(conn):
    from app import recommend
    for name, cat in [('Génifique Yeux', 'Moisturiser'), ('Génifique Yeux Light-Pearl', 'Serum'), ('Day SPF', 'Sunscreen')]:
        pid = conn.execute("INSERT INTO products(name, brand, category, created_at) VALUES (?, '', ?, '2026-11-01')",
                           (name, cat)).lastrowid
        conn.execute("INSERT INTO bottles(product_id, created_at) VALUES (?, '2026-11-01')", (pid,))
    r = recommend.recommend(conn, 'AM', {'outdoor': None, 'indoor': None, 'uv_index': None})
    # one eye product per routine (two eye creams add nothing); they take turns
    assert [s['bottle']['name'] for s in r['steps']] == ['Génifique Yeux', 'Day SPF']
    assert r['steps'][0]['timer_seconds'] == 30 and 'sunscreen' not in r['steps'][0]['reason']
    assert any('used for this step today' in o['reason'] for o in r['left_out'])



def test_one_serum_suited_to_the_time_of_day(conn):
    add(conn, 'Niacinamide 10% + Zinc 1%', 'Serum')
    add(conn, 'Vitamin C Suspension', 'Serum')
    assert names(recommend.recommend(conn, 'AM', MILD)) == ['Vitamin C Suspension']


def test_routine_is_capped_and_optional_steps_go_first(conn):
    for name, cat in [('Gentle Cleanser', 'Cleanser'), ('Hydrating Toner', 'Toner'), ('Niacinamide Serum', 'Serum'),
                      ('Eye Cream', 'Serum'), ('Day Lotion', 'Moisturiser'), ('Sun Fluid SPF 50', 'Sunscreen')]:
        add(conn, name, cat)
    rec = recommend.recommend(conn, 'AM', MILD)
    assert len(rec['steps']) == recommend.MAX_PRODUCTS
    assert 'Hydrating Toner' not in names(rec) and 'Eye Cream' in names(rec)
    assert any('5 products or fewer' in o['reason'] for o in rec['left_out'])


def test_skin_state_rules():
    s = recommend.skin_state
    assert s({'name': 'Foaming Cleanser', 'category': 'Cleanser'})['state'] == 'wet'
    assert s({'name': 'Retinol 0.5%', 'category': 'Serum'})['state'] == 'dry'
    assert s({'name': 'Hydra Cream', 'category': 'Moisturiser'})['state'] == 'damp'
    assert s({'name': 'Niacinamide 10%', 'category': 'Serum'})['state'] is None
