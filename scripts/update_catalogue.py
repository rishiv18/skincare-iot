"""Download the Open Beauty Facts export (~21 MB, updated daily) and rebuild the local match index.
Usage: .venv/Scripts/python scripts/update_catalogue.py [--if-older-than DAYS]"""
import argparse
import sys
import time
from pathlib import Path

import requests

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from app import obf_index  # noqa: E402
from app.lookup import HEADERS  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--if-older-than', type=float, default=0, help='skip if the index is newer than this many days')
    args = ap.parse_args()
    index = obf_index.INDEX
    if args.if_older_than and index.exists() and time.time() - index.stat().st_mtime < args.if_older_than * 86400:
        print(f'Catalogue is up to date ({index}).')
        return
    obf_index.DATA.mkdir(exist_ok=True)
    tmp = obf_index.EXPORT.with_suffix('.part')
    print('Downloading the Open Beauty Facts export...')
    try:
        with requests.get(obf_index.EXPORT_URL, headers=HEADERS, stream=True, timeout=60) as r:
            r.raise_for_status()
            with open(tmp, 'wb') as f:
                for chunk in r.iter_content(1 << 20):
                    f.write(chunk)
    except requests.RequestException as e:
        print(f'Download failed ({e}); keeping the existing catalogue.')
        return
    tmp.replace(obf_index.EXPORT)
    print(f'Indexed {obf_index.build_index():,} products into {index}.')


if __name__ == '__main__':
    main()
