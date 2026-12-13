"""AC2: a mobile that hits a member-enterprise contact raises is_existing_member."""
from __future__ import annotations

from tests.conftest import AGENT_A, HEADERS, company_factory, contact_factory, lead_factory


def test_contact_of_active_member_marks_existing_member(client, db, aclog):
    company = company_factory(db, lifecycle="active", owner=AGENT_A)
    contact = contact_factory(db, company=company, mobile="13800138000")
    lead_factory(db, mobile="13800138000", days_ago=20)
    resp = client.post(
        "/api/crm/leads",
        json={"name": "老会员新需求", "mobile": "138 0013 8000", "company_name": company.name},
        headers=HEADERS,
    )
    assert resp.status_code == 201, resp.text
    hint = resp.json()["duplicate_hint"]
    aclog.check("AC2", "hint.match_type", "existing_contact", hint["match_type"])
    aclog.check("AC2", "hint.is_existing_member", True, hint["is_existing_member"])
    aclog.check("AC2", "hint.contact_id", str(contact.id), hint["contact_id"])
    aclog.check("AC2", "hint.company_id", str(company.id), hint["company_id"])
    aclog.check("AC2", "hint.score", 100, hint["score"])


def test_contact_of_at_risk_member_marks_existing_member(client, db, aclog):
    company = company_factory(db, lifecycle="at_risk", name="上海云帆数据服务有限公司")
    contact_factory(db, company=company, mobile="13700137000")
    resp = client.post(
        "/api/crm/leads",
        json={"name": "风险会员", "mobile": "13700137000", "company_name": company.name},
        headers=HEADERS,
    )
    hint = resp.json()["duplicate_hint"]
    aclog.check("AC2", "at_risk.is_existing_member", True, hint["is_existing_member"])
    aclog.check("AC2", "at_risk.match_type", "existing_contact", hint["match_type"])


def test_contact_of_churned_company_is_not_a_member(client, db, aclog):
    company = company_factory(db, lifecycle="churned", name="杭州蓝湾文化传媒有限公司")
    contact = contact_factory(db, company=company, mobile="13600136000")
    resp = client.post(
        "/api/crm/leads",
        json={"name": "流失企业", "mobile": "13600136000", "company_name": company.name},
        headers=HEADERS,
    )
    hint = resp.json()["duplicate_hint"]
    aclog.check("AC2", "churned.is_existing_member", False, hint["is_existing_member"])
    aclog.check("AC2", "churned.contact_id", str(contact.id), hint["contact_id"])


def test_member_company_hit_without_contact_still_marks_member(client, db, aclog):
    company = company_factory(db, lifecycle="active", name="深圳前海智联科技有限公司")
    lead_factory(db, company=company.name, mobile="13300133000", days_ago=40)
    resp = client.post(
        "/api/crm/leads",
        json={
            "name": "同名企业新线索",
            "mobile": "13400134000",
            "company_name": "深圳前海智联科技有限公司",
        },
        headers=HEADERS,
    )
    hint = resp.json()["duplicate_hint"]
    aclog.check("AC2", "company_only.match_type", "core_name", hint["match_type"])
    aclog.check("AC2", "company_only.score", 90, hint["score"])
    aclog.check("AC2", "company_only.is_existing_member", True, hint["is_existing_member"])


def test_duplicates_endpoint_exposes_member_facts(client, db, aclog):
    company = company_factory(db, lifecycle="active")
    contact = contact_factory(db, company=company, mobile="13800138000")
    lead_factory(db, mobile="13800138000", days_ago=2)
    created = client.post(
        "/api/crm/leads",
        json={"name": "会员线索", "mobile": "13800138000", "company_name": company.name},
        headers=HEADERS,
    ).json()
    resp = client.get(f"/api/crm/leads/{created['lead']['id']}/duplicates", headers=HEADERS)
    body = resp.json()
    aclog.check("AC2", "duplicates.is_existing_member", True, body["is_existing_member"])
    aclog.check("AC2", "duplicates.contact_id", str(contact.id), body["contact_id"])
    aclog.check("AC2", "duplicates.company_id", str(company.id), body["company_id"])