"""Single clock entry point so tests can freeze time."""
from __future__ import annotations

from datetime import datetime, timezone


def utcnow() -> datetime:
    """Naive UTC timestamp used by every table and every rule."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_now() -> datetime:
    """FastAPI dependency; overridden in tests to freeze the clock."""
    return utcnow()