"""Real HTTP reproduction of AC2 and AC4 against PostgreSQL 16 through uvicorn.

Usage, from the repository root, with the schema already built by
``alembic upgrade head`` and the service running:

* ``CRM_DATABASE_URL``: the PostgreSQL 16 test DSN (also used by uvicorn)
* ``CRM_HTTP_BASE_URL``: origin of the running service
* run ``python scripts/http_pg_repro.py``

The script seeds fictional rows with SQLAlchemy, sends real HTTP requests with
httpx and prints request/response evidence plus PASS assertions. Credentials
and the real service host never reach the transcript: request lines use the
``<service-host>:<service-port>`` label.
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from datetime import timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import httpx
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.core.clock import utcnow
from app.models import Company, Contact, Lead
from crm.dedup.company import core_name
from crm.dedup.text import normalize_mobile

ORG = uuid.UUID("11111111-1111-1111-1111-111111111111")
AGENT = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
ACTOR = uuid.UUID("22222222-2222-2222-2222-222222222222")
PERMS = "crm.lead.create,crm.lead.read,crm.lead.merge"
HEADERS = {"X-User-Id": str(ACTOR), "X-Org-Id": str(ORG), "X-Perms": PERMS}
MEMBER_NAME = "深圳市前海智联科技发展有限公司"
SIMILAR_NAME = "深圳市前海智联科技发展有限公司南山分部"
MEMBER_MOBILE = "13800138000"
ORIGIN_LABEL = "<service-host>:<service-port>"
TRUNCATE_SQL = (
    "TRUNCATE crm_lead_interaction, crm_lead, crm_contact, crm_company, crm_change_log "
    "RESTART IDENTITY CASCADE"
)


def dump(value) -> str:
    return json.dumps(value, ensure_ascii=False)


def seed(database_url: str) -> dict:
    engine = create_engine(database_url, pool_pre_ping=True, future=True)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    now = utcnow()
    with factory() as session:
        session.execute(text(TRUNCATE_SQL))
        company = Company(
            org_id=ORG,
            site_id=uuid.uuid4(),
            name=MEMBER_NAME,
            core_name=core_name(MEMBER_NAME),
            lifecycle_status="active",
            owner_user_id=AGENT,
            created_at=now - timedelta(days=400),
            updated_at=now - timedelta(days=400),
        )
        session.add(company)
        session.flush()
        contact = Contact(
            org_id=ORG,
            site_id=uuid.uuid4(),
            company_id=company.id,
            name="会员企业联系人",
            mobile=MEMBER_MOBILE,
            mobile_norm=normalize_mobile(MEMBER_MOBILE),
            created_at=now - timedelta(days=300),
            updated_at=now - timedelta(days=300),
        )
        lead_a = Lead(
            org_id=ORG,
            site_id=uuid.uuid4(),
            name="历史线索-会员联系人同号",
            mobile=MEMBER_MOBILE,
            mobile_norm=normalize_mobile(MEMBER_MOBILE),
            company_name=MEMBER_NAME,
            company_core_name=core_name(MEMBER_NAME),
            status="new",
            owner_user_id=AGENT,
            owner_assigned_at=now - timedelta(days=20),
            initial_score=0,
            source="manual",
            created_at=now - timedelta(days=20),
            updated_at=now - timedelta(days=20),
        )
        lead_b = Lead(
            org_id=ORG,
            site_id=uuid.uuid4(),
            name="相似企业名线索",
            mobile="13700137000",
            mobile_norm=normalize_mobile("13700137000"),
            company_name=SIMILAR_NAME,
            company_core_name=core_name(SIMILAR_NAME),
            status="new",
            initial_score=0,
            source="manual",
            created_at=now - timedelta(days=5),
            updated_at=now - timedelta(days=5),
        )
        session.add_all([contact, lead_a, lead_b])
        session.commit()
        seeded = {
            "company_id": str(company.id),
            "contact_id": str(contact.id),
            "lead_a_id": str(lead_a.id),
            "lead_b_id": str(lead_b.id),
        }
        print("=== seed: direct SQLAlchemy inserts into the Alembic-migrated PostgreSQL 16 schema ===")
        print(f"seed clock (UTC): {now.isoformat()}")
        print(f"crm_company: id={company.id} name={MEMBER_NAME} core_name={company.core_name} lifecycle_status=active owner_user_id={AGENT}")
        print(f"crm_contact: id={contact.id} company_id={company.id} name=会员企业联系人 mobile={MEMBER_MOBILE} mobile_norm={contact.mobile_norm}")
        print(f"crm_lead A: id={lead_a.id} mobile={MEMBER_MOBILE} company_name={MEMBER_NAME} created_at={(now - timedelta(days=20)).isoformat()} status=new owner_user_id={AGENT}")
        print(f"crm_lead B: id={lead_b.id} mobile=13700137000 company_name={SIMILAR_NAME} created_at={(now - timedelta(days=5)).isoformat()} status=new")
    with engine.connect() as connection:
        similarity = connection.execute(
            text("SELECT similarity(lower(:left_name), lower(:right_name))"),
            {"left_name": MEMBER_NAME, "right_name": SIMILAR_NAME},
        ).scalar_one()
    engine.dispose()
    print(f"pg_trgm similarity(MEMBER_NAME, SIMILAR_NAME) = {float(similarity):.8f}")
    return seeded


def call(client: httpx.Client, method: str, path: str, payload: dict | None = None):
    print(f"\n>>> {method} {ORIGIN_LABEL}{path}")
    print(f"    headers: {dump(HEADERS)}")
    if payload is not None:
        print(f"    json: {dump(payload)}")
    response = client.request(method, path, headers=HEADERS, json=payload)
    try:
        body = response.json()
    except ValueError:
        body = response.text
    print(f"<<< HTTP {response.status_code}")
    print(f"    json: {dump(body)}")
    return response, body


def run_ac2(client: httpx.Client, seeded: dict) -> None:
    print("\n=== AC2: mobile hits a contact of an active member enterprise ===")
    created, body = call(
        client,
        "POST",
        "/api/crm/leads",
        {
            "name": "老会员新需求",
            "mobile": "+86 138-0013-8000",
            "company_name": MEMBER_NAME,
        },
    )
    assert created.status_code == 201, created.text
    hint = body["duplicate_hint"]
    key = {
        "match_type": hint["match_type"],
        "score": hint["score"],
        "is_existing_member": hint["is_existing_member"],
        "contact_id": hint["contact_id"],
        "company_id": hint["company_id"],
        "lead_id": hint["lead_id"],
        "owner_user_id": hint["owner_user_id"],
    }
    print("KEY AC2 duplicate_hint: " + dump(key))
    assert hint["match_type"] == "existing_contact"
    assert hint["is_existing_member"] is True
    assert hint["score"] == 100
    assert hint["contact_id"] == seeded["contact_id"]
    assert hint["company_id"] == seeded["company_id"]
    assert hint["lead_id"] == seeded["lead_a_id"]
    probe_id = body["lead"]["id"]

    duplicates, dup_body = call(client, "GET", f"/api/crm/leads/{probe_id}/duplicates")
    assert duplicates.status_code == 200, duplicates.text
    dup_key = {
        "lead_id": dup_body["lead_id"],
        "is_existing_member": dup_body["is_existing_member"],
        "contact_id": dup_body["contact_id"],
        "company_id": dup_body["company_id"],
        "candidates": [
            {
                "lead_id": item["lead_id"],
                "match_type": item["match_type"],
                "score": item["score"],
                "is_existing_member": item["is_existing_member"],
            }
            for item in dup_body["candidates"]
        ],
    }
    print("KEY AC2 duplicates: " + dump(dup_key))
    assert dup_body["lead_id"] == probe_id
    assert dup_body["is_existing_member"] is True
    assert dup_body["contact_id"] == seeded["contact_id"]
    assert dup_body["company_id"] == seeded["company_id"]
    by_lead = {item["lead_id"]: item for item in dup_body["candidates"]}
    assert set(by_lead) == {seeded["lead_a_id"], seeded["lead_b_id"]}
    assert [item["score"] for item in dup_body["candidates"]] == [100, 70]
    assert by_lead[seeded["lead_a_id"]]["match_type"] == "mobile"
    assert by_lead[seeded["lead_a_id"]]["score"] == 100
    assert by_lead[seeded["lead_a_id"]]["is_existing_member"] is True
    assert by_lead[seeded["lead_b_id"]]["match_type"] == "company_name"
    assert by_lead[seeded["lead_b_id"]]["score"] == 70
    assert by_lead[seeded["lead_b_id"]]["is_existing_member"] is True
    print("PASS AC2: existing_contact + is_existing_member=true; GET duplicates also returns the pg_trgm company_name candidate at 70 points")


def run_ac4(client: httpx.Client) -> None:
    print("\n=== AC4: converted lead as a duplicate record returns 409 ===")
    master_resp, master_body = call(
        client, "POST", "/api/crm/leads",
        {"name": "AC4 主记录", "mobile": "13600136000", "status": "new"},
    )
    assert master_resp.status_code == 201, master_resp.text
    converted_resp, converted_body = call(
        client, "POST", "/api/crm/leads",
        {"name": "AC4 已成交记录", "mobile": "13500135000", "status": "converted"},
    )
    assert converted_resp.status_code == 201, converted_resp.text
    master_id = master_body["lead"]["id"]
    converted_id = converted_body["lead"]["id"]
    print(f"created master_id={master_id} status={master_body['lead']['status']}; converted_id={converted_id} status={converted_body['lead']['status']}")

    merge_resp, merge_body = call(
        client, "POST", "/api/crm/leads/merge",
        {"master_id": master_id, "duplicate_ids": [converted_id], "confirm": True},
    )
    assert merge_resp.status_code == 409, merge_resp.text
    detail = merge_body["detail"]
    print("KEY AC4 409 detail: " + dump(detail))
    assert detail["code"] == "converted_lead_immutable"
    assert detail["lead_id"] == converted_id

    master_get, master_get_body = call(client, "GET", f"/api/crm/leads/{master_id}")
    assert master_get.status_code == 200, master_get.text
    print("KEY AC4 master after conflict: " + dump({
        "status": master_get_body["status"],
        "merged_into_id": master_get_body["merged_into_id"],
        "deleted_at": master_get_body["deleted_at"],
    }))
    assert master_get_body["status"] == "new"
    assert master_get_body["merged_into_id"] is None
    assert master_get_body["deleted_at"] is None

    converted_get, converted_get_body = call(client, "GET", f"/api/crm/leads/{converted_id}")
    assert converted_get.status_code == 200, converted_get.text
    print("KEY AC4 converted after conflict: " + dump({
        "status": converted_get_body["status"],
        "merged_into_id": converted_get_body["merged_into_id"],
        "deleted_at": converted_get_body["deleted_at"],
    }))
    assert converted_get_body["status"] == "converted"
    assert converted_get_body["merged_into_id"] is None
    assert converted_get_body["deleted_at"] is None
    print("PASS AC4: converted as duplicate -> HTTP 409 converted_lead_immutable; master remains new and converted row is untouched")


def main() -> int:
    database_url = (os.getenv("CRM_DATABASE_URL") or "").strip()
    base_url = (os.getenv("CRM_HTTP_BASE_URL") or "").strip().rstrip("/")
    if not database_url or not base_url:
        raise SystemExit("CRM_DATABASE_URL and CRM_HTTP_BASE_URL are required")
    seeded = seed(database_url)
    with httpx.Client(base_url=base_url, timeout=30.0) as client:
        run_ac2(client, seeded)
        run_ac4(client)
    print("\nRESULT: PASS (AC2 + AC4 over real HTTP on PostgreSQL 16)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
