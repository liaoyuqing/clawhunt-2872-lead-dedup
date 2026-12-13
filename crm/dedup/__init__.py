from crm.dedup.company import core_name
from crm.dedup.lead import (
    DedupResult,
    DuplicateHint,
    LeadCandidate,
    build_hint,
    find_duplicates,
    score_pair,
)
from crm.dedup.text import normalize_mobile, trigram_similarity

__all__ = [
    "core_name",
    "normalize_mobile",
    "trigram_similarity",
    "find_duplicates",
    "build_hint",
    "score_pair",
    "DedupResult",
    "DuplicateHint",
    "LeadCandidate",
]