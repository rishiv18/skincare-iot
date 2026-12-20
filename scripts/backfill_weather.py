"""Fill missed outdoor-weather slots (laptop asleep or offline) from Open-Meteo's 15-minute history.

Usage: .venv\Scripts\python scripts\backfill_weather.py [--since 2026-12-13]
Filled rows are marked source='backfill'. Safe to run again: only empty slots are filled.
Open-Meteo keeps about 3 months of past 15-minute data on this endpoint (past_days <= 92).
"""
import argparse
import shutil
import sqlite3
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

from app import weather_backfill  # noqa: E402
from app.config import get_settings  # noqa: E402
from weather_logger import LATITUDE, LONGITUDE  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--since', help='first UTC day to fill (YYYY-MM-DD); default 7 days ago')
    a = ap.parse_args()
    now = datetime.now(timezone.utc)
    start = (datetime.fromisoformat(a.since).replace(tzinfo=timezone.utc) if a.since
             else datetime.combine((now - timedelta(days=6)).date(), datetime.min.time(), timezone.utc))
    end = now - timedelta(minutes=15)   # the current slot is left to the live logger
    db = Path(get_settings().db_path)
    backup = db.with_name(db.name + '.backup-before-backfill')
    if not backup.exists():
        shutil.copy2(db, backup)
    history = weather_backfill.fetch(LATITUDE, LONGITUDE, past_days=min(92, (now - start).days + 1))
    with sqlite3.connect(db) as conn:
        r = weather_backfill.backfill(conn, LATITUDE, LONGITUDE, start, end, history)
    print(f"Filled {r['filled']} slots from {start:%d %b} to now; {r['missing_history']} had no history.")
    if r['compared']:
        print(f"Accuracy check on {r['compared']} slots that have a live poll: Open-Meteo history differs by "
              f"{r['mean_abs_diff_c']} C and {r['mean_abs_diff_rh']} % RH on average.")


if __name__ == '__main__':
    main()
