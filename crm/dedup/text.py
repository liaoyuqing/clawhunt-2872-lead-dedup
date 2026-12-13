"""Text normalisation helpers shared by lead and company dedup."""
from __future__ import annotations

import re

_NON_DIGIT = re.compile(r"\D+")


def normalize_mobile(raw: str | None) -> str | None:
    """Keep digits only and drop the mainland +86 prefix."""
    if not raw:
        return None
    digits = _NON_DIGIT.sub("", raw)
    if not digits:
        return None
    if digits.startswith("0086"):
        digits = digits[4:]
    elif digits.startswith("86") and len(digits) == 13:
        digits = digits[2:]
    return digits or None


def trigram_set(text: str) -> set[str]:
    """Trigram set with PostgreSQL padding (two leading spaces, one trailing)."""
    padded = "  " + text + " "
    return {padded[i : i + 3] for i in range(len(padded) - 2)}


def trigram_similarity(left: str | None, right: str | None) -> float:
    """Jaccard similarity over trigram sets; identical to pg_trgm on flat strings."""
    if not left or not right:
        return 0.0
    a = trigram_set(left)
    b = trigram_set(right)
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)