"""The hand-on-face coverage demo (coverage/): JS logic via node, and the session saver."""
import csv
import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'coverage'))
import serve  # noqa: E402


def test_coverage_js():
    node = shutil.which('node')
    if not node:
        pytest.skip('node not installed')
    r = subprocess.run([node, str(ROOT / 'tests' / 'js' / 'coverage.test.js')], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def row(t=0.0, **kw):
    base = {'t_s': t, 'face_found': 1, 'hands_on_face': 1, 'active': 'nose', 'total': 10.0,
            'forehead': 0, 'left_cheek': 0, 'right_cheek': 0, 'nose': 50.0, 'chin': 0, 'speed': ''}
    base.update(kw)
    return base


def test_save_session_writes_csv_and_summary(tmp_path):
    payload = {'started': '20261220-143000', 'rows': [row(0), row(0.07, total=12.5)],
               'summary': {'duration_s': 0.07, 'total': 12.5, 'pct': {}, 'dwell_s': {}}}
    c, j = serve.save_session(payload, tmp_path)
    assert c.name == 'coverage_20261220-143000.csv' and j.name == 'coverage_20261220-143000.json'
    with c.open(newline='') as f:
        rows = list(csv.DictReader(f))
    assert list(rows[0].keys()) == list(row().keys())
    assert rows[1]['total'] == '12.5'
    assert json.loads(j.read_text())['total'] == 12.5


@pytest.mark.parametrize('payload', [
    {'started': '../../evil', 'rows': [row()]},
    {'started': '20261220-143000', 'rows': []},
    {'started': '20261220-143000', 'rows': ['nope']},
    {'started': '20261220-143000'},
    {'started': '20261220-143000', 'rows': [{'Bad Name': 1}]},
    {'started': '20261220-143000', 'rows': [{f'c{i}': 0 for i in range(41)}]},
    'not a dict',
])
def test_save_session_rejects_bad_payloads(tmp_path, payload):
    with pytest.raises(ValueError):
        serve.save_session(payload, tmp_path)
    assert not list(tmp_path.iterdir())


def test_save_session_does_not_overwrite(tmp_path):
    p = {'started': '20261220-143000', 'rows': [row()]}
    c1, _ = serve.save_session(p, tmp_path)
    c2, _ = serve.save_session(p, tmp_path)
    assert c1 != c2 and c1.exists() and c2.exists()


# --- grams per area -------------------------------------------------------------------------------------------

FMAP = serve.load_face_map()
NAMES = FMAP['zones'] + FMAP['avoid']
ZONE = [NAMES[s[5]] for s in FMAP['samples']]
SERUM = ['forehead', 'nose', 'left_cheek', 'right_cheek', 'chin']


def touches_on(*zones, n=5):
    return [n if z in zones else 0 for z in ZONE]


def make_db(path, events):
    con = sqlite3.connect(path)
    con.execute('CREATE TABLE usage_events(id INTEGER PRIMARY KEY, event_id TEXT, lifted_at TEXT, returned_at TEXT, used_g REAL)')
    con.executemany('INSERT INTO usage_events(event_id, lifted_at, returned_at, used_g) VALUES (?,?,?,?)', events)
    con.commit()
    con.close()


def test_dock_usage_sums_face_sized_lifts_around_the_recording(tmp_path):
    db = tmp_path / 'd.db'
    make_db(db, [('a', '2026-12-20T14:00:00+00:00', '2026-12-20T14:00:10+00:00', 0.5),   # 10 min before: no
                 ('b', '2026-12-20T14:07:00+00:00', '2026-12-20T14:07:20+00:00', 0.31),  # 3 min before: yes
                 ('c', '2026-12-20T14:10:30+00:00', '2026-12-20T14:10:40+00:00', 0.2),   # during: yes
                 ('d', '2026-12-20T14:10:50+00:00', '2026-12-20T14:11:00+00:00', 130.0),  # bottle moved: no
                 ('e', '2026-12-20T14:12:00+00:00', '2026-12-20T14:12:05+00:00', 0.4),   # after: no
                 # bottle off for 2 hours, back during the window 2.5 g lighter (seen 2026-12-20): no
                 ('f', '2026-12-20T12:04:00+00:00', '2026-12-20T14:10:20+00:00', 2.5),
                 # lifted in the window but off for 6 min: no
                 ('g', '2026-12-20T14:05:30+00:00', '2026-12-20T14:11:31+00:00', 0.5)])
    u = serve.dock_usage('2026-12-20T14:10:00Z', '2026-12-20T14:11:40Z', db)
    assert u['available'] and u['grams'] == 0.51
    assert [e['event_id'] for e in u['events']] == ['b', 'c', 'd', 'g']
    assert [e['counted'] for e in u['events']] == [True, True, False, False]
    assert serve.dock_usage('2026-12-20T14:10:00Z', '2026-12-20T14:11:30Z', tmp_path / 'none.db')['available'] is False
    with pytest.raises(ValueError):
        serve.dock_usage('2026-12-20T14:10:00Z', '2026-12-20T13:00:00Z', db)
    with pytest.raises(ValueError):
        serve.dock_usage('not a time', '2026-12-20T13:00:00Z', db)


def test_dock_live_reports_the_scale_and_new_lifts(tmp_path):
    from datetime import datetime, timezone
    db = tmp_path / 'd.db'
    make_db(db, [('old', '2026-12-20T14:00:00+00:00', '2026-12-20T14:00:10+00:00', 0.5),
                 ('new', '2026-12-20T14:10:00+00:00', '2026-12-20T14:10:12+00:00', 0.31)])
    con = sqlite3.connect(db)
    con.execute('CREATE TABLE weights(id INTEGER PRIMARY KEY, grams REAL, received_at TEXT)')
    con.execute("INSERT INTO weights(grams, received_at) VALUES (45.2, '2026-12-20T14:10:20+00:00')")
    con.commit()
    con.close()
    now = datetime(2026, 12, 20, 14, 10, 22, tzinfo=timezone.utc)
    live = serve.dock_live('2026-12-20T14:09:00Z', db, now)
    assert live['connected'] and live['grams'] == 45.2 and live['age_s'] == 2
    assert [e['event_id'] for e in live['events']] == ['new'] and live['events'][0]['counted']
    later = datetime(2026, 12, 20, 14, 11, 0, tzinfo=timezone.utc)
    assert serve.dock_live('2026-12-20T14:09:00Z', db, later)['connected'] is False      # no reading for 40 s
    assert serve.dock_live('2026-12-20T14:09:00Z', tmp_path / 'none.db')['connected'] is False
    with pytest.raises(ValueError):
        serve.dock_live('yesterday', db)


def test_dose_spreads_grams_by_contact_over_skin_area():
    t = touches_on('left_cheek')
    d = serve.dose(t, 0.3, set(SERUM), 3, FMAP)
    cheek = sum(a for a, z in zip(FMAP['area'], ZONE) if z == 'left_cheek')
    assert d['mg_per_cm2_covered'] == round(300 / cheek, 2)
    assert abs(sum(v * a for v, a in zip(d['per_point'], FMAP['area'])) - 300) < 0.5
    assert serve.dose(t, None, set(SERUM), 3, FMAP) is None
    assert serve.dose(touches_on(n=2), 0.3, set(SERUM), 3, FMAP)['mg_per_cm2_covered'] is None   # nothing covered


def test_dose_matches_the_browser(tmp_path):
    """coverage.js and serve.py compute mg/cm² the same way (the report and the history agree)."""
    node = shutil.which('node')
    if not node:
        pytest.skip('node not installed')
    t = [(i * 7) % 11 for i in range(len(ZONE))]
    script = ("const C=require(%s);const t=new C.CoverageTracker({product:'serum'});"
              "t.touches.set(%s);process.stdout.write(JSON.stringify(t.dose(0.42)))") % (
        json.dumps(str(ROOT / 'coverage' / 'coverage.js')), json.dumps(t))
    js = json.loads(subprocess.run([node, '-e', script], capture_output=True, text=True, check=True).stdout)
    py = serve.dose(t, 0.42, set(SERUM), 3, FMAP)
    for k in ('target_cm2', 'covered_cm2', 'mg_per_cm2_target', 'mg_per_cm2_covered'):
        assert js[k] == py[k], k
    assert max(abs(a - b) for a, b in zip(js['per_point'], py['per_point'])) < 0.002


def save(tmp_path, started, touches, grams=None, product='serum'):
    summary = {'product': product, 'target': SERUM, 'min_frames': 3, 'touches': touches, 'total': 50, 'grams': grams}
    _, j = serve.save_session({'started': started, 'rows': [row()], 'summary': summary}, tmp_path)
    return j


def test_save_stores_dose_and_rejects_silly_grams(tmp_path):
    j = save(tmp_path, '20261220-150000', touches_on('left_cheek'), grams=0.3)
    assert json.loads(j.read_text())['dose']['grams'] == 0.3
    with pytest.raises(ValueError):
        save(tmp_path, '20261220-150001', touches_on('left_cheek'), grams=130)


def test_set_grams_recomputes_dose(tmp_path):
    j = save(tmp_path, '20261220-150000', touches_on('left_cheek'))
    assert json.loads(j.read_text()).get('dose') is None
    d = serve.set_grams(j.stem, 0.4, tmp_path, FMAP)
    assert d['grams_source'] == 'typed' and d['dose']['grams'] == 0.4
    assert json.loads(j.read_text())['dose']['grams'] == 0.4
    for bad in [('../x', 0.4), (j.stem, -1), (j.stem, 50), ('coverage_20991231-000000', 0.4)]:
        with pytest.raises(ValueError):
            serve.set_grams(*bad, tmp_path, FMAP)


def test_history_finds_the_usually_missed_spots(tmp_path):
    # 3 serum sessions: cheeks every time, nose in one, forehead never; one weighed; an eye cream and an
    # old-format session are ignored
    save(tmp_path, '20261220-150000', touches_on('left_cheek', 'right_cheek', 'nose'), grams=0.3)
    save(tmp_path, '20261220-150100', touches_on('left_cheek', 'right_cheek'))
    save(tmp_path, '20261220-150200', touches_on('left_cheek', 'right_cheek', 'chin'))
    save(tmp_path, '20261220-150300', touches_on('eyes'), product='eye_cream')
    (tmp_path / 'coverage_20261220-140000.json').write_text(json.dumps({'product': 'serum', 'total': 40}))
    h = serve.history('serum', tmp_path, FMAP)
    assert h['n'] == 3 and h['n_with_grams'] == 1
    z = h['zones']
    assert z['left_cheek']['covered_pct'] == 100 and z['left_cheek']['usually_missed_pct'] == 0
    assert z['forehead']['covered_pct'] == 0 and z['forehead']['usually_missed_pct'] == 100
    assert round(z['nose']['covered_pct']) == 33 and z['nose']['usually_missed_pct'] == 100
    assert z['forehead']['mg_per_cm2'] == 0 and z['left_cheek']['mg_per_cm2'] > 0
    assert len(h['covered_frac']) == len(ZONE)
    assert serve.history('sunscreen', tmp_path, FMAP)['n'] == 0
