from app import adherence


def step(status='completed', required=1, used=None, target=None, timer=None, skipped=0):
    return {'status': status, 'required': required, 'used_g': used, 'target_g': target, 'timer_seconds': timer,
            'wait_skipped': skipped}


def test_perfect_routine_scores_100():
    r = adherence.score([step(used=1.0, target=1.0), step(used=0.3, target=0.3, timer=60)], right_taps=2)
    assert r['score'] == 100 and r['parts'] == {'completion': 1, 'dose': 1, 'waits': 1, 'bottle': 1}


def test_skips_overdosing_and_skipped_waits_lower_the_score():
    r = adherence.score([step(used=2.0, target=1.0), step(status='skipped'), step(used=0.3, target=0.3, timer=60, skipped=1)],
                        right_taps=1, wrong_taps=1)
    assert r['parts']['completion'] == round(2 / 3, 3) and r['parts']['dose'] == 0.5 and r['parts']['waits'] == 0
    assert r['score'] == round(100 * (0.5 * 2 / 3 + 0.25 * 0.5 + 0.15 * 0 + 0.1 * 0.5))


def test_unmeasured_parts_are_left_out():
    r = adherence.score([step(), step(required=0, status='skipped')])
    assert r['parts'] == {'completion': 1} and r['score'] == 100
