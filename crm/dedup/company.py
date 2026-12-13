"""Enterprise core-name function, reused by lead dedup for the 90-point rule."""
from __future__ import annotations

import re

_BRACKETED = re.compile(r"[（(][^）)]*[）)]")
_SEPARATORS = re.compile(r"[\s\u3000·•.,，、\-—_/\\\\]+")
_LEGAL_SUFFIXES = (
    "有限责任公司",
    "股份有限公司",
    "集团有限公司",
    "有限公司",
    "集团",
    "公司",
)


def core_name(name: str | None) -> str:
    """Strip region brackets, separators and legal suffixes, return a comparable key."""
    if not name:
        return ""
    text = _BRACKETED.sub("", name)
    text = _SEPARATORS.sub("", text).casefold()
    changed = True
    while changed:
        changed = False
        for suffix in _LEGAL_SUFFIXES:
            if text.endswith(suffix) and len(text) > len(suffix):
                text = text[: -len(suffix)]
                changed = True
                break
    return text