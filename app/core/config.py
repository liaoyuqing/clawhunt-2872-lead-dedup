"""Runtime configuration. Every value is read from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache


def _env_int(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return int(raw)


def _env_float(name: str, default: float) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return float(raw)


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    """Process configuration; no credential is ever baked into the code."""

    database_url: str
    lead_dedup_days: int = 180
    name_trgm_threshold: float = 0.7
    merge_max_duplicates: int = 10
    audit_channel: str = "table"

    @classmethod
    def from_env(cls) -> "Settings":
        url = os.getenv("CRM_DATABASE_URL") or os.getenv("DATABASE_URL")
        if not url:
            raise RuntimeError("CRM_DATABASE_URL is not set")
        return cls(
            database_url=url,
            lead_dedup_days=_env_int("CRM_LEAD_DEDUP_DAYS", 180),
            name_trgm_threshold=_env_float("CRM_LEAD_TRGM_THRESHOLD", 0.7),
            merge_max_duplicates=_env_int("CRM_LEAD_MERGE_MAX", 10),
            audit_channel=os.getenv("CRM_AUDIT_CHANNEL", "table").strip().lower(),
        )


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings.from_env()