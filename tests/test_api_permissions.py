"""Auth stub, duplicate listing and merge validation boundaries."""
from __future__ import annotations

from tests.conftest import (
    AGENT_A,
    HEADERS,
    NOW,
    ORG,
    OTHER_ORG,
    company_factory,
    contact_factory,
    lead_factory,
)

NO_MERGE_PERMS = {**HEADERS, "X-Perms": "crm.lead.create,crm.lead.read"}


def test_requests_without_identity_are_rejected(client, db):
    lead = lead_factory(db)
    assert client.post("/api/crm/leads", json={"name": "无身份"}).status_code == 401
    assert client.get(f"/api/crm/leads/{lead.id}/duplicates").status_code == 401
    assert client.post("/api/crm/leads/merge", json={"master_id": str(lead.id), "duplicate_ids": [str(lead.id)], "confirm": True}).status_code == 401


def test_merge_requires_merge_permission(client, db):
    master = lead_factory(db)
    dup = lead_factory(db)
    response = client.post(
        "/api/crm/leads/merge",
        json={"master_id": str(master.id), "duplicate_ids": [str(dup.id)], "confirm": True},
        headers=NO_MERGE_PERMS,
    )
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "permission_denied"


def test_duplicates_endpoint_lists_sorted_candidates(client, db):
    company = company_factory(db, name="北京星辰科技有限公司", lifecycle="active", owner=AGENT_A)
    contact = contact_factory(db, company=company, mobile="13800138000")
    by_mobile = lead_factory(db, mobile="13800138000", company="北京星辰科技有限公司", days_ago=4)
    by_core = lead_factory(db, mobile="13900139000", company="深圳市前海智联科技发展有限公司", days_ago=9)
    by_name = lead_factory(db, mobile="13700137000", company="深圳市前海智联科技发展有限公司南山分部", days_ago=2)
    probe = lead_factory(db, mobile="13800138000", company="深圳市前海智联科技发展有限公司", days_ago=0)
    response = client.get(f"/api/crm/leads/{probe.id}/duplicates", headers=HEADERS)
    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["score"] for item in body["candidates"]] == [100, 90, 70]
    assert body["candidates"][0]["lead_id"] == str(by_mobile.id)
    assert body["is_existing_member"] is True
    assert body["contact_id"] == str(contact.id)
    assert body["company_id"] == str(company.id)


def test_duplicates_endpoint_unknown_lead(client, db):
    response = client.get("/api/crm/leads/00000000-0000-0000-0000-000000000000/duplicates", headers=HEADERS)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "lead_not_found"


def test_merge_validation_boundaries(client, db):
    master = lead_factory(db)
    other = lead_factory(db)
    assert client.post("/api/crm/leads/merge", json={"master_id": str(master.id), "duplicate_ids": [str(other.id)], "confirm": False}, headers=HEADERS).status_code == 400
    assert client.post("/api/crm/leads/merge", json={"master_id": str(master.id), "duplicate_ids": [], "confirm": True}, headers=HEADERS).status_code == 422
    eleven = [str(lead_factory(db).id) for _ in range(11)]
    assert client.post("/api/crm/leads/merge", json={"master_id": str(master.id), "duplicate_ids": eleven, "confirm": True}, headers=HEADERS).status_code == 422
    repeated = client.post("/api/crm/leads/merge", json={"master_id": str(master.id), "duplicate_ids": [str(other.id), str(other.id)], "confirm": True}, headers=HEADERS)
    assert repeated.status_code == 400 and repeated.json()["detail"]["code"] == "duplicate_repeated"
    self_merge = client.post("/api/crm/leads/merge", json={"master_id": str(master.id), "duplicate_ids": [str(master.id)], "confirm": True}, headers=HEADERS)
    assert self_merge.status_code == 400 and self_merge.json()["detail"]["code"] == "duplicate_is_master"


def test_merge_rejects_missing_and_cross_org_duplicates(client, db):
    master = lead_factory(db)
    cross_org = lead_factory(db, org=OTHER_ORG)
    response = client.post(
        "/api/crm/leads/merge",
        json={"master_id": str(master.id), "duplicate_ids": [str(cross_org.id)], "confirm": True},
        headers=HEADERS,
    )
    assert response.status_code == 404
    unknown = client.post(
        "/api/crm/leads/merge",
        json={"master_id": str(master.id), "duplicate_ids": ["00000000-0000-0000-0000-000000000000"], "confirm": True},
        headers=HEADERS,
    )
    assert unknown.status_code == 404