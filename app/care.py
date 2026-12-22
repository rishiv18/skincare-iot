"""Looking after each bottle: when it must be used by, whether it has been stored too warm, and how it is applied.

Use by: the earlier of the expiry date printed on the pack and the opened date plus the period after opening
(the open-jar "12M" symbol). The opened date is the user's, else the first time the bottle was used in a routine.

Storage: each product has a safe range (its own, else a default from its type and ingredients). The dock's SHT31
sits where the products are kept, so its readings say how long each bottle has spent outside that range.

Application: rinse off or leave on, and where (face, eye area, spot). The product's setting, else from its type
and name.
"""
import re
from datetime import date, datetime, timedelta

from app import clock

SOON_DAYS = 14                     # "use soon" this many days before the use-by date
EXPOSURE_WINDOW = timedelta(days=7)
WARM_HOURS = 6                     # hours outside the range in the last week before a bottle is flagged
MAX_GAP = timedelta(minutes=5)     # a reading counts for at most this long (gaps in the data count as unknown)
DEFAULT_RANGE = (5.0, 30.0)
SENSITIVE_RANGE = (5.0, 25.0)      # vitamin C and retinoids break down faster in heat


def pao_months(text: str | None) -> int | None:
    """'12M', '12 months', '6 M', '1 year' -> months."""
    if not text:
        return None
    t = text.strip().lower()
    m = re.search(r'(\d+(?:\.\d+)?)\s*(m\b|mo|month|y|yr|year)?', t)
    if not m:
        return None
    n = float(m.group(1))
    unit = m.group(2) or 'm'
    return int(round(n * 12 if unit.startswith('y') else n))


def add_months(d: date, months: int) -> date:
    y, m = divmod(d.month - 1 + months, 12)
    year, month = d.year + y, m + 1
    for day in (d.day, 30, 29, 28):
        try:
            return date(year, month, day)
        except ValueError:
            continue


def _date(text: str | None) -> date | None:
    if not text:
        return None
    try:
        return date.fromisoformat(text[:10])
    except ValueError:
        return None


def use_by(bottle: dict, today: date) -> dict:
    """{'date', 'source': 'printed'|'opened', 'days_left', 'status': 'ok'|'soon'|'expired'|'unknown', 'opened_on'}"""
    printed = _date(bottle.get('expiry_date'))
    opened = _date(bottle.get('opened_on'))
    months = pao_months(bottle.get('period_after_opening'))
    candidates = []
    if printed:
        candidates.append((printed, 'printed'))
    if opened and months:
        candidates.append((add_months(opened, months), 'opened'))
    if not candidates:
        return {'date': None, 'source': None, 'days_left': None, 'status': 'unknown', 'opened_on': bottle.get('opened_on')}
    when, source = min(candidates)
    left = (when - today).days
    status = 'expired' if left < 0 else 'soon' if left <= SOON_DAYS else 'ok'
    return {'date': when.isoformat(), 'source': source, 'days_left': left, 'status': status,
            'opened_on': bottle.get('opened_on')}


def _sensitive(product: dict) -> bool:
    from app.recommend import actives_of           # avoid an import cycle
    return bool(actives_of(product) & {'vitamin_c', 'retinoid'})


def storage_range(product: dict) -> tuple[float, float, str]:
    lo, hi = product.get('store_min_c'), product.get('store_max_c')
    if lo is not None or hi is not None:
        return (lo if lo is not None else DEFAULT_RANGE[0]), (hi if hi is not None else DEFAULT_RANGE[1]), 'product'
    if _sensitive(product):
        return (*SENSITIVE_RANGE, 'vitamin C and retinoids break down faster when warm')
    return (*DEFAULT_RANGE, 'typical for skincare')


def readings(conn, now: datetime) -> list[tuple[datetime, float]]:
    """The dock's temperature readings for the exposure window, oldest first."""
    since = clock.iso(now - EXPOSURE_WINDOW)
    return [(clock.parse(r['sampled_at']), r['temperature']) for r in conn.execute(
        'SELECT sampled_at, temperature FROM readings WHERE sampled_at >= ? AND temperature IS NOT NULL '
        'ORDER BY sampled_at', (since,))]


def exposure(series: list[tuple[datetime, float]], lo: float, hi: float, since: datetime | None = None) -> dict:
    """Hours spent above/below the range; each reading counts until the next one (at most MAX_GAP)."""
    above = below = covered = 0.0
    peak = None
    for (t, temp), nxt in zip(series, series[1:] + [None]):
        if since and t < since:
            continue
        span = min((nxt[0] - t) if nxt else timedelta(seconds=30), MAX_GAP).total_seconds() / 3600
        covered += span
        peak = temp if peak is None else max(peak, temp)
        if temp > hi:
            above += span
        elif temp < lo:
            below += span
    return {'hours_above': round(above, 1), 'hours_below': round(below, 1), 'hours_covered': round(covered, 1),
            'peak_c': None if peak is None else round(peak, 1)}


def storage(product: dict, series, opened_on: str | None = None) -> dict:
    lo, hi, why = storage_range(product)
    opened = _date(opened_on)
    since = datetime(opened.year, opened.month, opened.day, tzinfo=clock.utcnow().tzinfo) if opened else None
    exp = exposure(series, lo, hi, since)
    outside = exp['hours_above'] + exp['hours_below']
    status = 'unknown' if not exp['hours_covered'] else 'warm' if exp['hours_above'] >= WARM_HOURS \
        else 'cold' if exp['hours_below'] >= WARM_HOURS else 'ok'
    return {'min_c': lo, 'max_c': hi, 'why': why, **exp, 'hours_outside': round(outside, 1), 'status': status}


RINSE_WORDS = ('wash', 'rinse', 'cleans', 'clay mask', 'mud mask', 'scrub', 'micellar')


def application(product: dict) -> dict:
    """{'kind': 'leave_on'|'rinse_off', 'area': 'face'|'eye'|'spot', 'text': short instruction}"""
    name = f" {(product.get('name') or '')} {(product.get('variant') or '')} ".lower()
    kind = product.get('application')
    if kind not in ('leave_on', 'rinse_off'):
        kind = 'rinse_off' if product.get('category') == 'Cleanser' or any(w in name for w in RINSE_WORDS) \
            else 'leave_on'
    area = product.get('area')
    if area not in ('face', 'eye', 'spot'):
        # "spot" is a spot treatment, but not "dark spot" / "spot fading" (all-over brightening), and a wash-off
        # product is never put on one spot (2026-12-21: a "Spot Fading Serum-In-Cleanser" lost its camera stage)
        spot = re.search(r'\b(spot|blemish|patch)\b', name) and not re.search(r'dark spot|spot[- ]?(fading|fade)', name)
        area = 'eye' if re.search(r'\b(eye|eyes|yeux|ojos|augen)\b', name) else \
            'spot' if spot and kind != 'rinse_off' else 'face'
    where = {'face': 'face', 'eye': 'around the eyes: pat gently on the orbital bone, not the lids',
             'spot': 'on the spot only'}[area]
    text = "Rinse off: massage in as directed, then rinse with water" if kind == 'rinse_off' else f'Leave on: apply to the {where}' \
        if area == 'face' else f'Leave on, {where}'
    return {'kind': kind, 'area': area, 'text': text}


def bottle_care(bottle: dict, series, today: date) -> dict:
    return {'use_by': use_by(bottle, today), 'storage': storage(bottle, series, bottle.get('opened_on')),
            'application': application(bottle)}
