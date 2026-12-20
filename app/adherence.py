"""Adherence score for one routine: how closely what was done matches what was planned (0-100).

Components (each 0-1; a component with nothing to measure is left out and the weights re-normalised):
- completion (50 %): required steps completed / required steps (all steps if none are required)
- dose (25 %):       for completed steps with a measured amount, 1 - |used - target| / target, floored at 0
- waits (15 %):      completed steps with a wait timer where the wait was not skipped
- bottle (10 %):     NFC taps on the right bottle / all taps during the routine
"""
WEIGHTS = {'completion': 0.5, 'dose': 0.25, 'waits': 0.15, 'bottle': 0.1}
VERSION = 'adherence-v1'


def score(steps: list[dict], right_taps: int = 0, wrong_taps: int = 0) -> dict:
    required = [s for s in steps if s['required']] or steps
    parts = {}
    if required:
        parts['completion'] = sum(s['status'] == 'completed' for s in required) / len(required)
    doses = [s for s in steps if s['status'] == 'completed' and s.get('used_g') is not None and s.get('target_g')]
    if doses:
        parts['dose'] = sum(max(0.0, 1 - abs(s['used_g'] - s['target_g']) / s['target_g']) for s in doses) / len(doses)
    waits = [s for s in steps if s['status'] == 'completed' and s.get('timer_seconds')]
    if waits:
        parts['waits'] = sum(not s.get('wait_skipped') for s in waits) / len(waits)
    if right_taps + wrong_taps:
        parts['bottle'] = right_taps / (right_taps + wrong_taps)
    total = sum(WEIGHTS[k] for k in parts)
    value = round(100 * sum(WEIGHTS[k] * v for k, v in parts.items()) / total) if total else None
    return {'score': value, 'parts': {k: round(v, 3) for k, v in parts.items()},
            'measured_doses': len(doses), 'timed_steps': len(waits), 'method': VERSION}
