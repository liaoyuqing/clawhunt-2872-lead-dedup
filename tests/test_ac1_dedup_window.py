"""AC1: 180-day window and the 100-point mobile rule, with a frozen clock."""
from __future__ import annotations

from tests.conftest import AGENT_A, HEADERS, lead_factory


def test_mobile_match_inside_window_scores_100(client, db, aclog):
    existing = lead_factory(
        db,
        mobile="13800138000",
        company="北京星辰科技有限公司",
        days_ago=179,
        owner=AGENT_A,
    )
    resp = client.post(
        "/api/crm/leads",
        json={
            "name": "新线索",
            "mobile": "+86 138-0013-8000",
            "company_name": "北京星辰科技有限公司",
        },
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    hint = resp.json()["duplicate_hint"]
    assert hint is not None, resp.text
    aclog.check("AC1", "create.status", 201, resp.status_code)
    aclog.check("AC1", "hint.match_type", "mobile", hint["match_type"])
    aclog.check("AC1", "hint.score", 100, hint["score"])
    aclog.check("AC1", "hint.lead_id", str(existing.id), hint["lead_id"])
    aclog.check("AC1", "hint.owner_user_id", str(AGENT_A), hint["owner_user_id"])


def test_lead_created_181_days_ago_is_outside_the_window(client, db, aclog):
    lead_factory(db, mobile="13900139000", days_ago=181)
    resp = client.post(
        "/api/crm/leads",
        json={"name": "新线索", "mobile": "13900139000"},
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    aclog.check("AC1", "hint@181d", None, resp.json()["duplicate_hint"])
    aclog.check("AC1", "create.status@181d", 201, resp.status_code)

    duplicates = client.get(f"/api/crm/leads/{resp.json()['lead']['id']}/duplicates", headers=HEADERS)
    assert duplicates.status_code == 200, duplicates.text
    aclog.check("AC1", "candidate_count@181d", 0, len(duplicates.json()["candidates"]))


def test_lead_created_exactly_180_days_ago_is_inside_the_window(client, db, aclog):
    existing = lead_factory(db, mobile="13700137000", days_ago=180)
    resp = client.post(
        "/api/crm/leads",
        json={"name": "边界线索", "mobile": "13700137000"},
        headers=HEADERS,
    )
    hint = resp.json()["duplicate_hint"]
    aclog.check("AC1", "hint@180d", 100, hint["score"])
    aclog.check("AC1", "hint.lead_id@180d", str(existing.id), hint["lead_id"])


def test_soft_deleted_lead_is_not_compared(client, db, aclog):
    lead_factory(db, mobile="13600136000", days_ago=10, deleted=True)
    resp = client.post(
        "/api/crm/leads",
        json={"name": "新线索", "mobile": "13600136000"},
        headers=HEADERS,
    )
    aclog.check("AC1", "hint_after_soft_delete", None, resp.json()["duplicate_hint"])


def test_field_window_env_shortens_comparison(client, db, aclog, monkeypatch):
    """CRM_LEAD_DEDUP_DAYS is honoured: 200 days is inside a 365-day window.
    """
    from app.core.config import get_settings

    monkeypatch.setenv("CRM_LEAD_DEDUP_DAYS", "365")
    get_settings.cache_clear()
    try:
        existing = lead_factory(db, mobile="13500135000", days_ago=200)
        resp = client.post(
            "/api/crm/leads",
            json={"name": "环境变量线索", "mobile": "13500135000"},
            headers=HEADERS,
        )
        hint = resp.json()["duplicate_hint"]
        aclog.check("AC1", "window_env_365_days.score", 100, hint["score"])
        aclog.check("AC1", "window_env_365_days.lead_id", str(existing.id), hint["lead_id"])
    finally:
        monkeypatch.delenv("CRM_LEAD_DEDUP_DAYS", raising=False)
        get_settings.cache_clear()


def test_intake_endpoint_computes_hint_after_insert(client, db, aclog):
    existing = lead_factory(db, mobile="13800138000", days_ago=5)
    resp = client.post(
        "/api/crm/leads/intake",
        json={"name": "入库线索", "mobile": "13800138000", "source": "channel_a"},
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    hint = resp.json()["duplicate_hint"]
    aclog.check("AC1", "intake.hint.score", 100, hint["score"])
    aclog.check("AC1", "intake.hint.lead_id", str(existing.id), hint["lead_id"])
    aclog.check("AC1", "intake.lead.source", "channel_a", resp.json()["lead"]["source"])