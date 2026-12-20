"""Export the coursework dataset to dataset/ (committed with the repo):
    dock_readings.csv     every SHT31 sample from the dock (30 s)
    weather_readings.csv  every Open-Meteo outdoor poll at home (15 min)
    locations.csv         the phone's positions (rounded to ~1 km) with the weather there
    combined_15min.csv    both on one 15-minute grid, ready for analysis
Run: .venv\\Scripts\\python.exe export_data.py
"""
from pathlib import Path

from app import dataset
from app.config import get_settings

if __name__ == '__main__':
    out = Path(__file__).resolve().parent / 'dataset'
    for name, n in dataset.export(get_settings().db_path, out).items():
        print(f'{name:<22} {n:>7} rows')
    print(f'Written to {out}')
