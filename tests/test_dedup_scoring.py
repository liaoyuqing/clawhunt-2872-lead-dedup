"""Scoring rules inside crm/dedup/lead.py and the window filter."""
from __future__ import annotations

from crm.dedup.company import core_name
from crm.dedup.lead import (
    CORE_NAME_SCORE,
    MOBILE_SCORE,
    NAME_SIMILARITY_SCORE,
    build_hint,
    find_duplicates,
    score_pair,
)
from crm.dedup.text import normalize_mobile, trigram_similarity
from tests.conftest import NOW, OTHER_ORG, lead_factory

SIMILAR_NAMES = ("深圳市前海智联科技发展有限公司", "深圳市前海智联科技发展有限公司南山分部")


def test_mobile_normalisation():
    assert normalize_mobile("138 0013 8000") == "13800138000"
    assert normalize_mobile("+86 138-0013-8000") == "13800138000"
    assert normalize_mobile("0086 13800138000") == "13800138000"
    assert normalize_mobile(None) is None


def test_core_name_strips_legal_suffix_and_brackets():
    assert core_name("北京星辰科技有限公司") == core_name("北京星辰科技（北京）有限公司")
    assert core_name("成都天府绿道文旅有限公司") != core_name("成都天府绿道文旅中心")


def test_name_similarity_reaches_threshold_without_core_match():
    left, right = SIMILAR_NAMES
    assert core_name(left) != core_name(right)
    similarity = trigram_similarity(left.casefold(), right.casefold())
    assert similarity >= 0.7, similarity
    assert score_pair("13800000001", "13800000002", core_name(left), core_name(right), similarity) == (
        "company_name",
        NAME_SIMILARITY_SCORE,
    )


def test_score_precedence():
    assert score_pair("13800138000", "13800138000", "甲", "乙", 0.1) == ("mobile", MOBILE_SCORE)
    assert score_pair("13800138000", "13900139000", "甲", "甲", 0.1) == ("core_name", CORE_NAME_SCORE)
    assert score_pair(None, None, "甲", "乙", 0.1) is None
    assert score_pair(None, None, "", "", 0.0) is None


def test_window_boundary_deleted_and_org_isolation(db):
    probe = lead_factory(db, mobile="13800138000", company="北京星辰科技有限公司")
    boundary = lead_factory(db, mobile="13800138000", days_ago=180)
    outside = lead_factory(db, mobile="13800138000", days_ago=181)
    deleted = lead_factory(db, mobile="13800138000", days_ago=10, deleted=True)
    other_org = lead_factory(db, mobile="13800138000", days_ago=5, org=OTHER_ORG)
    result = find_duplicates(db, probe, now=NOW)
    ids = {candidate.lead_id for candidate in result.candidates}
    assert ids == {boundary.id}
    assert result.candidates[0].score == 100
    assert outside.id not in ids and deleted.id not in ids and other_org.id not in ids


def test_core_name_and_similarity_scores_from_window(db):
    probe = lead_factory(db, mobile="13800138000", company=SIMILAR_NAMES[0], days_ago=0)
    same_core = lead_factory(db, mobile="13900139000", company="深圳市前海智联科技发展有限公司（总部）", days_ago=12)
    similar = lead_factory(db, mobile="13700137000", company=SIMILAR_NAMES[1], days_ago=8)
    result = find_duplicates(db, probe, now=NOW)
    scores = {candidate.lead_id: candidate.score for candidate in result.candidates}
    assert scores[same_core.id] == CORE_NAME_SCORE
    assert scores[similar.id] == NAME_SIMILARITY_SCORE
    assert build_hint(result).lead_id == same_core.id


def test_hint_is_none_without_candidates(db):
    probe = lead_factory(db, mobile="13600136000", company="成都天府绿道文旅有限公司")
    assert build_hint(find_duplicates(db, probe, now=NOW)) is None