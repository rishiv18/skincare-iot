"""Use-by dates, storage exposure from the dock's temperature readings, and how products are applied."""
from datetime import date, datetime, timedelta, timezone

from app import care

T0 = datetime(2026, 11, 16, 7, 0, tzinfo=timezone.utc)


def test_period_after_opening_parsing():
    assert care.pao_months('12M') == 12
    assert care.pao_months('6 months') == 6
    assert care.pao_months('1 year') == 12
    assert care.pao_months('') is None and care.pao_months('n/a') is None


def test_use_by_is_the_earlier_of_printed_and_opened_plus_pao():
    today = date(2026, 12, 1)
    b = {'opened_on': '2026-06-15', 'period_after_opening': '6M', 'expiry_date': '2027-05-01'}
    u = care.use_by(b, today)
    assert u['date'] == '2026-12-15' and u['source'] == 'opened' and u['status'] == 'soon'
    assert care.use_by({**b, 'expiry_date': '2026-11-30'}, today)['status'] == 'expired'
    assert care.use_by({'expiry_date': '2027-08-01'}, today)['status'] == 'ok'
    assert care.use_by({}, today)['status'] == 'unknown'
    assert care.add_months(date(2026, 8, 31), 6) == date(2027, 2, 28)


def test_storage_range_defaults_and_exposure():
    assert care.storage_range({'name': 'Vitamin C Serum'})[:2] == (5.0, 25.0)
    assert care.storage_range({'name': 'Lotion'})[:2] == (5.0, 30.0)
    assert care.storage_range({'name': 'Lotion', 'store_max_c': 20})[:2] == (5.0, 20)
    # 30 s readings: 8 hours at 27 °C, then 2 hours at 21 °C
    series = [(T0 + timedelta(seconds=30 * i), 27.0 if i < 960 else 21.0) for i in range(1200)]
    s = care.storage({'name': 'Vitamin C Serum'}, series)
    assert s['status'] == 'warm' and s['hours_above'] == 8.0 and s['peak_c'] == 27.0
    assert care.storage({'name': 'Lotion'}, series)['status'] == 'ok'
    # only time since the bottle was opened counts; gaps in the data are not counted as exposure
    gap = [(T0, 27.0), (T0 + timedelta(hours=10), 27.0)]
    assert care.exposure(gap, 5, 25)['hours_above'] == 0.1
    assert care.storage({'name': 'Lotion'}, [])['status'] == 'unknown'


def test_application_defaults():
    assert care.application({'name': 'Foaming Cleanser', 'category': 'Cleanser'})['kind'] == 'rinse_off'
    assert care.application({'name': 'Clay Mask', 'category': 'Other'})['kind'] == 'rinse_off'
    a = care.application({'name': 'Advanced Génifique Yeux', 'category': 'Serum'})
    assert a['kind'] == 'leave_on' and a['area'] == 'eye'
    assert care.application({'name': 'Lotion', 'application': 'rinse_off'})['kind'] == 'rinse_off'


def test_spot_fading_cleanser_is_a_whole_face_product():
    from app.care import application
    assert application({'name': 'Bright Reveal Spot Fading Serum-In-Cleanser', 'category': 'Cleanser'})['area'] == 'face'
    assert application({'name': 'Dark Spot Corrector', 'category': 'Serum'})['area'] == 'face'
    assert application({'name': 'Blemish Spot Gel', 'category': 'Treatment'})['area'] == 'spot'
