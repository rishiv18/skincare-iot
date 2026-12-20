"""How complete is the week's data? Run from the repo root:
    .venv\\Scripts\\python.exe scripts\\collection_status.py [days]
Prints, per UTC day, dock samples (expected one per 30 s) and weather polls
(one per 15 min), the gaps, and whether collection is running now.
Exit code 1 if either source has gone quiet, so it can be used as a check.
"""
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import dataset            # noqa: E402
from app.config import get_settings  # noqa: E402

STALE_S = {'dock': 120, 'weather': 1800}


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 7
    now = datetime.now(timezone.utc)
    with sqlite3.connect(get_settings().db_path) as conn:
        cov = dataset.coverage(conn, days, now)
    print(f"{'Day (UTC)':<12}{'Dock samples':>14}{'':>7}{'Weather polls':>15}{'':>7}{'Phone positions':>17}")
    for d in cov['days']:
        print(f"{d['day']:<12}{d['dock']:>14}{d['dock_pct']:>6}%{d['weather']:>15}{d['weather_pct']:>6}%"
              f"{d['positions']:>17}")
    quiet = False
    for source, latest in cov['latest'].items():
        age = (now - latest).total_seconds() if latest else None
        ok = age is not None and age <= STALE_S[source]
        quiet |= not ok
        when = f"{int(age // 60)} min ago" if age is not None else 'never'
        print(f"\n{source}: last sample {when} - {'collecting' if ok else 'NOT COLLECTING'}")
        gaps = cov['gaps'][source]
        if gaps:
            total_h = sum((b - a).total_seconds() for a, b in gaps) / 3600
            print(f"  {len(gaps)} gaps, {total_h:.1f} h missing. Longest:")
            for a, b in sorted(gaps, key=lambda g: g[0] - g[1])[:3]:
                print(f"   {a:%a %d %b %H:%M} -> {b:%a %d %b %H:%M} UTC ({(b - a).total_seconds() / 3600:.1f} h)")
    sys.exit(1 if quiet else 0)


if __name__ == '__main__':
    main()
