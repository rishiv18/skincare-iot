"""Which products to use in today's routine, in what order, for how long. Explainable rules, no AI:
every chosen or left-out product carries the reason, so the user (and the report) can see why.

1. Time of day: the product's own setting if the user gave one; otherwise sunscreen and vitamin C are
   morning products, retinoids, exfoliating acids and benzoyl peroxide are evening products (sun sensitivity),
   "night"/"day" in the name decides, and everything else suits both.
2. Order: cleanser -> toner -> serum -> moisturiser -> sunscreen (thinnest to thickest, sunscreen last).
3. One product per step (cleanse, tone, treat, eye, moisturise, protect) and at most MAX_PRODUCTS in a routine:
   dermatology guidance is a short routine of cleanse, treat, moisturise, protect (3-5 products); a second
   serum or eye cream of the same kind adds irritation and time, not benefit. Eye products are their own step
   after the serum, so they never compete with the face moisturiser. When there is a choice, the serum whose
   active suits the time of day wins (vitamin C in the morning, a retinoid at night), the weather decides the
   moisturiser (richer when the air is cold or dry, lighter when warm and humid), then the one used least
   recently, so products of the same type take turns day to day. Over the cap, optional steps go first
   (other, then toner, then eye).
4. Clashing actives are never combined in one routine (retinoid + acid, retinoid + vitamin C,
   retinoid + benzoyl peroxide, vitamin C + acid); the one used least recently wins, so they alternate.
   Exfoliating acids are left out if used in the last 48 hours.
5. Sunscreen is required when today's UV index is 3 or more (or unknown), optional below that.
6. Dose: the product's own amount, else the typical amount for its type. Wait/leave-on time: the product's own
   setting, else what its directions say ("leave on for 10 minutes"), else a short absorb time by type.
7. Care: a bottle past its use-by date is left out; one due soon, or stored too warm/cold for 6 h or more in
   the last week (the dock's temperature sensor), is still used but the reason says so. Rinse-off products
   (masks, washes) go straight after the cleanser, before leave-on layers.
8. Where you have been (the iPhone's positions, places.py): "outside" is the weather where the phone is.
   In the evening, a day out in cold (< 8 °C) or dry (< 45 % RH) air asks for a richer moisturiser, and
   strong sun while out (UV 6 or more) leaves exfoliating acids and retinoids out that night, so
   sun-stressed skin isn't irritated further.
"""
import re
from datetime import timedelta

from app import care, clock
from app.lookup import TYPICAL_DOSE

ORDER = ['Cleanser', 'Toner', 'Serum', 'Eye', 'Moisturiser', 'Sunscreen', 'Other']
SLOTS = {'Cleanser': 1, 'Toner': 1, 'Serum': 1, 'Eye': 1, 'Moisturiser': 1, 'Sunscreen': 1, 'Other': 1}
MAX_PRODUCTS = 5
DROP_FIRST = ['Other', 'Toner', 'Eye']               # over the cap, these steps go first
SUITS = {'AM': {'vitamin_c'}, 'PM': {'retinoid', 'acid'}}   # serum actives that fit the time of day
EYE_DOSE_G = 0.1                                   # a rice-grain amount for both eyes

ACTIVES = {
    'retinoid': ('retinol', 'retinal', 'retinaldehyde', 'retinyl', 'tretinoin', 'adapalene',
                 'hydroxypinacolone retinoate', 'granactive retinoid'),
    'acid': ('glycolic', 'lactic acid', 'mandelic', 'salicylic', 'aha', 'bha', 'gluconolactone', 'exfoliat',
             'peel'),
    'vitamin_c': ('ascorbic', 'ascorbyl', 'vitamin c', 'ascorbate'),
    'benzoyl_peroxide': ('benzoyl peroxide',),
}
ACTIVE_NAMES = {'retinoid': 'a retinoid', 'acid': 'an exfoliating acid', 'vitamin_c': 'vitamin C',
                'benzoyl_peroxide': 'benzoyl peroxide'}
CLASHES = [('retinoid', 'acid'), ('retinoid', 'vitamin_c'), ('retinoid', 'benzoyl_peroxide'), ('vitamin_c', 'acid')]
PM_ACTIVES = {'retinoid', 'acid', 'benzoyl_peroxide'}
RICH = ('cream', 'balm', 'rich', 'butter', 'ointment', 'night', 'barrier', 'nourish')
LIGHT = ('gel', 'lotion', 'fluid', 'light', 'water', 'oil-free', 'oil free', 'matte')
WAIT_BY_TYPE = {'Toner': 30, 'Serum': 60, 'Eye': 30}          # seconds to let a layer absorb before the next
MASK_WAIT_S = 600
EXFOLIANT_GAP = timedelta(hours=48)
UV_SUNSCREEN = 3
UV_SUN_STRESSED = 6       # UV met while out, above which strong actives wait a night


def _words(text: str | None) -> str:
    return f" {(text or '').lower()} "


def actives_of(product: dict) -> set[str]:
    """Actives named in the product name, or in the first ten ingredients (low down the list they are
    usually pH adjusters or traces, e.g. lactic acid in a moisturiser)."""
    name = _words(f"{product.get('name')} {product.get('variant') or ''}")
    first = ', '.join((product.get('ingredients') or '').lower().split(',')[:10])
    found = set()
    for active, keys in ACTIVES.items():
        for k in keys:
            short = len(k) <= 3                       # "aha"/"bha" only as whole words in the name
            if (re.search(rf'\b{k}\b', name) if short else k in name) or (not short and k in first):
                found.add(active)
    return found


def time_of_day(product: dict) -> tuple[str, str]:
    """('AM' | 'PM' | 'both', why)."""
    if product.get('time_of_day') in ('AM', 'PM', 'both'):
        return product['time_of_day'], 'your setting'
    if product.get('category') == 'Sunscreen':
        return 'AM', 'sun protection is for daytime'
    actives = actives_of(product)
    pm = actives & PM_ACTIVES
    if pm:
        return 'PM', f'{ACTIVE_NAMES[sorted(pm)[0]]} makes skin more sun-sensitive, so it is used at night'
    if 'vitamin_c' in actives:
        return 'AM', 'vitamin C protects against daytime UV and pollution'
    name = _words(product.get('name'))
    if ' night ' in name or 'overnight' in name or 'sleeping' in name:
        return 'PM', 'it is a night product'
    if ' day ' in name or 'spf' in name:
        return 'AM', 'it is a day product'
    return 'both', ''


def wait_seconds(product: dict, routine: str, has_sunscreen_after: bool) -> tuple[int | None, str]:
    if product.get('leave_on_s'):
        return int(product['leave_on_s']), 'your setting'
    directions = (product.get('dose_note') or '').lower()
    m = re.search(r'(?:leave|wait|let|keep)[^.]{0,40}?(\d+)\s*(?:-|to)?\s*(\d+)?\s*(minute|min|second|sec)', directions)
    if m:
        n = int(m.group(2) or m.group(1))
        return (n * 60 if m.group(3).startswith('min') else n), 'from its directions'
    if 'mask' in _words(product.get('name')):
        return MASK_WAIT_S, 'masks are left on for about 10 minutes'
    if step_of(product) == 'Moisturiser' and routine == 'AM' and has_sunscreen_after:
        return 60, 'let it settle before sunscreen'
    step = step_of(product)
    if step in WAIT_BY_TYPE:
        return WAIT_BY_TYPE[step], 'let it absorb before the next layer'
    return None, ''


def _weather_need(cond: dict, routine: str = 'AM') -> tuple[str | None, str]:
    """'rich', 'light' or None, with the reason. In the evening the day out comes first."""
    exp = cond.get('exposure') or {}
    if routine == 'PM' and exp.get('hours_out'):
        cold, dry = exp.get('min_temperature_c'), exp.get('min_humidity')
        if cold is not None and cold < 8:
            return 'rich', f"you were out in the cold today (down to {cold:.0f} °C, {exp['hours_out']:.0f} h out)"
        if dry is not None and dry < 45:
            return 'rich', f"you were out in dry air today (down to {dry:.0f} % RH)"
    out, ind = cond.get('outdoor') or {}, cond.get('indoor') or {}
    t, rh, irh = out.get('temperature_c'), out.get('humidity'), ind.get('humidity')
    if t is not None and t < 8:
        return 'rich', f'it is cold outside ({t:.0f} °C)'
    if rh is not None and rh < 45:
        return 'rich', f'the air outside is dry ({rh:.0f} % RH)'
    if irh is not None and irh < 35:
        return 'rich', f'the air indoors is dry ({irh:.0f} % RH)'
    if t is not None and rh is not None and t > 22 and rh > 65:
        return 'light', f'it is warm and humid ({t:.0f} °C, {rh:.0f} % RH)'
    return None, ''


def _texture(product: dict) -> str | None:
    name = _words(f"{product.get('name')} {product.get('variant') or ''}")
    if any(w in name for w in RICH):
        return 'rich'
    if any(w in name for w in LIGHT):
        return 'light'
    return None


def skin_state(product: dict) -> dict:
    """How wet the skin should be for this product: {'state': 'wet'|'damp'|'dry'|None, 'why': ...}.
    Only what dermatology sources say: cleansers go on a face wetted with lukewarm water (AAD, Face washing 101);
    moisturiser on still-damp skin to hold the water in (AAD, dry-skin tips); retinoids on dry skin 20-30 min
    after washing, as wet skin raises irritation (AAD; Cleveland Clinic, Retinol). Anything else: no rule."""
    if care.application(product)['kind'] == 'rinse_off':
        return {'state': 'wet', 'why': 'wet your face with lukewarm water first'}
    if 'retinoid' in actives_of(product):
        return {'state': 'dry', 'why': 'a retinoid goes on fully dry skin'}
    if product.get('category') == 'Moisturiser':
        return {'state': 'damp', 'why': 'moisturiser holds in more water on slightly damp skin'}
    return {'state': None, 'why': ''}


def step_of(product: dict) -> str:
    """The routine step a product fills: its type, except eye products, which have their own step."""
    if product.get('category') != 'Sunscreen' and care.application(product)['area'] == 'eye':
        return 'Eye'
    return product.get('category') if product.get('category') in ORDER else 'Other'


def last_used(conn) -> dict[int, str]:
    return {r['bottle_id']: r['at'] for r in conn.execute(
        "SELECT bottle_id, MAX(resolved_at) AS at FROM session_steps WHERE status='completed' GROUP BY bottle_id")}


def bottles(conn) -> list[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT b.id AS bottle_id, b.led_position, b.status, p.id AS product_id, p.name, p.brand, p.category, "
        "p.variant, p.ingredients, p.dose_g, p.dose_note, p.time_of_day, p.leave_on_s, p.image_url, "
        "p.period_after_opening, p.store_min_c, p.store_max_c, p.application, p.area, b.opened_on, b.expiry_date "
        "FROM bottles b JOIN products p ON p.id = b.product_id WHERE b.status = 'active' ORDER BY b.id")]


def recommend(conn, routine: str, cond: dict, now=None) -> dict:
    now = now or clock.utcnow()
    used = last_used(conn)
    need, need_why = _weather_need(cond, routine)
    sun_uv = (cond.get('exposure') or {}).get('max_uv')
    sun_stressed = routine == 'PM' and sun_uv is not None and sun_uv >= UV_SUN_STRESSED
    uv = cond.get('uv_index')
    chosen, left_out = [], []

    def leave(b, why):
        left_out.append({'bottle': _public(b), 'reason': why})

    def recency(b):                                    # never used first, then the oldest use
        return used.get(b['bottle_id']) or ''

    candidates = []
    series = care.readings(conn, now)
    today = clock.parse(clock.iso(now)).date()
    for b in bottles(conn):
        b['use_by'] = care.use_by(b, today)
        b['storage'] = care.storage(b, series, b.get('opened_on'))
        if b['use_by']['status'] == 'expired':
            leave(b, f"past its use-by date ({_day(b['use_by']['date'])}); replace it")
            continue
        when, why = time_of_day(b)
        if when not in (routine, 'both'):
            leave(b, f"{'morning' if when == 'AM' else 'evening'} only: {why}")
            continue
        if b['category'] == 'Other' and not b.get('time_of_day'):
            leave(b, 'its type is "Other": set its type, or choose Morning/Evening for it in Products')
            continue
        b['actives'] = actives_of(b)
        b['step'] = step_of(b)
        strong = b['actives'] & {'acid', 'retinoid'}
        if sun_stressed and strong:
            leave(b, f"you were out under UV {sun_uv:.0f} today; {ACTIVE_NAMES[sorted(strong)[0]]} could irritate "
                     'sun-stressed skin, so it waits until tomorrow night')
            continue
        if 'acid' in b['actives'] and used.get(b['bottle_id']) \
                and now - clock.parse(used[b['bottle_id']]) < EXFOLIANT_GAP:
            leave(b, 'exfoliating acid used in the last 2 days; leave 2-3 days between uses')
            continue
        candidates.append(b)

    for category in ORDER:
        group = [b for b in candidates if b['step'] == category]
        if not group:
            continue
        def fit(b):
            texture = _texture(b) if category == 'Moisturiser' else None
            suits = 0 if category == 'Serum' and b['actives'] & SUITS[routine] else 1
            return (suits, 0 if need and texture == need else 1, recency(b))
        group.sort(key=fit)
        for b in group:
            clash = next(((c, x, y) for c in chosen for x, y in CLASHES
                          if (x in b['actives'] and y in c['actives']) or (y in b['actives'] and x in c['actives'])),
                         None)
            if clash:
                c = clash[0]
                leave(b, f"{ACTIVE_NAMES[clash[1]]} and {ACTIVE_NAMES[clash[2]]} shouldn't be used together; "
                         f"{c['name']} is used today and they take turns")
                continue
            picked = [c for c in chosen if c['step'] == category]
            if len(picked) >= SLOTS[category]:
                leave(b, f"{picked[0]['name']} is used for this step today"
                      + (f' ({need_why})' if category == 'Moisturiser' and need and _texture(picked[0]) == need else
                         ' (used least recently)'))
                continue
            reason = []
            if category == 'Moisturiser' and need and _texture(b) == need:
                reason.append(f'{need} texture because {need_why}')
            chosen.append({**b, 'why': reason})

    for step in DROP_FIRST:
        while len(chosen) > MAX_PRODUCTS and any(c['step'] == step for c in chosen):
            c = next(c for c in chosen if c['step'] == step)
            chosen.remove(c)
            leave(c, f'a routine works best with {MAX_PRODUCTS} products or fewer; it takes a turn another day')

    # rinse-off products (masks, washes) come straight after the cleanser, before anything is left on the skin
    rank = lambda c: 0.5 if c['category'] != 'Cleanser' and care.application(c)['kind'] == 'rinse_off' \
        else ORDER.index(c['step'])
    chosen.sort(key=rank)
    for c in chosen:
        u, st = c['use_by'], c['storage']
        if u['status'] == 'soon':
            c['why'].append(f"use it up: best before {_day(u['date'])}")
        if st['status'] == 'warm':
            c['why'].append(f"stored above {st['max_c']:.0f} °C for {st['hours_above']:.0f} h this week; "
                            'heat can weaken it, keep it somewhere cooler')
        elif st['status'] == 'cold':
            c['why'].append(f"stored below {st['min_c']:.0f} °C for {st['hours_below']:.0f} h this week")
        if care.application(c)['kind'] == 'rinse_off' and c['category'] != 'Cleanser':
            c['why'].append('rinse-off, so it goes before leave-on layers')
    has_sun = any(c['category'] == 'Sunscreen' for c in chosen)
    steps = []
    for i, c in enumerate(chosen):
        required = c['category'] in ('Cleanser', 'Moisturiser')
        if c['category'] == 'Sunscreen':
            required = uv is None or uv >= UV_SUNSCREEN
            c['why'].append(f'UV index {uv:.0f} today' if uv is not None else 'UV forecast unavailable, so protect anyway')
        later_sun = has_sun and any(x['category'] == 'Sunscreen' for x in chosen[i + 1:])
        wait, wait_why = wait_seconds(c, routine, later_sun)
        if wait:
            c['why'].append(f'wait {_duration(wait)}: {wait_why}')
        when, when_why = time_of_day(c)
        if when != 'both' and when_why != 'your setting':
            c['why'].append(when_why)
        if c['step'] == 'Eye':
            c['why'].append('eye care: its own step, before moisturiser')
        target = c['dose_g'] if c.get('dose_g') else EYE_DOSE_G if c['step'] == 'Eye' else \
            TYPICAL_DOSE.get(c['category'], (None, None))[0]
        steps.append({'routine_step_id': None, 'position': i, 'bottle_id': c['bottle_id'], 'required': int(required),
                      'timer_seconds': wait, 'target_g': target,
                      'reason': '; '.join(c['why']) or f"{c['category'].lower()} step",
                      'bottle': _public(c)})
    return {'routine': routine, 'conditions': cond, 'steps': steps, 'left_out': left_out}


def _duration(s: int) -> str:
    return f'{s // 60} min' if s >= 60 and s % 60 == 0 else f'{s} s' if s < 60 else f'{s // 60} min {s % 60} s'


def _day(iso: str) -> str:
    d = clock.parse(iso + 'T00:00:00+00:00') if len(iso) == 10 else clock.parse(iso)
    return f"{d.day} {d.strftime('%b %Y')}"


def _public(b: dict) -> dict:
    return {k: b.get(k) for k in ('bottle_id', 'product_id', 'name', 'brand', 'category', 'led_position', 'image_url')}
