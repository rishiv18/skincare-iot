from datetime import datetime, timezone


def utcnow() -> datetime:
    """Current UTC time. Tests monkeypatch this to move the clock."""
    return datetime.now(timezone.utc)


def iso(dt: datetime) -> str:
    return dt.isoformat()


def parse(value: str) -> datetime:
    return datetime.fromisoformat(value)
