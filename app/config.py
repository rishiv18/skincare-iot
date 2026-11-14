import os
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Settings:
    db_path: str
    api_key: str | None
    led_positions: int = 5
    dock_offline_s: float = 5
    abandon_after_s: float = 7200
    tz: str = 'Europe/London'
    dock_only: bool = False


def get_settings() -> Settings:
    """Read settings from the environment on every call so tests can override them."""
    return Settings(
        db_path=os.environ.get('SKINCARE_DB') or str(REPO / 'skincare_data.db'),
        api_key=os.environ.get('SKINCARE_API_KEY') or None,
        led_positions=int(os.environ.get('LED_POSITIONS') or 5),
        dock_only=os.environ.get('SKINCARE_DOCK_ONLY') == '1',
    )
