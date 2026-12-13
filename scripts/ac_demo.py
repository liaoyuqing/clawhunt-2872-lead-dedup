"""End-to-end AC walkthrough over the HTTP API, printing one PASS line per assertion.

Usage:  python scripts/ac_demo.py
"""
from __future__ import annotations

import os
import sys
import uuid
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("CRM_DATABASE_URL", "sqlite+pysqlite:///:memory:")

from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine  # noqa: E402
from sqlalchemy.orm import sessionmaker  # noqa: E402
from sqlalchemy.pool import StaticPool  # noqa: E402

from app.core.clock import get_now  # noqa: E402
from app.core.db import get_session  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import Base  # noqa: E402
from app.models.crm import Company, Contact, Lead  # noqa: E402
from crm.dedup.company import core_name  # noqa: E402
from crm.dedup.text import normalize_mobile  # noqa: E402

NOW = datetime(2026, 12, 1, 9, 0, 0)
ORG = uuid.UUID("11111111-1111-1111-1111-111111111111")
AGENT = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
ACTOR = uuid.UUID("22222222-2222-2222-2222-222222222222")
HEADERS = {
    "X-User-Id": str(ACTOR),
    "X-Org-Id": str(ORG),
    "X-Perms": "crm.lead.create,crm.lead.read,crm.lead.merge",
}

FAILED: list[str] = []


def check(ac: str, item: str, expected, actual) -> None:
    ok = expected == actual
    if not ok:
        FAILED.append(f"{ac} {item}")
    print(f"{ac} | {item:<28} | expected={expected!r:<28} | actual={actual!r:<28} | {'PASS' if ok else 'FAIL'}")


def lead(session, **kwargs) -> Lead:
    days_ago = kwargs.pop("days_ago", 0)
    created = NOW - timedelta(days=days_ago)
    mobile = kwargs.pop("mobile", None)
    company = kwargs.pop("company", None)
    row = Lead(
        org_id=ORG,
        site_id=uuid.uuid4(),
        name=kwargs.pop("name", "演示线索"),
        mobile=mobile,
        mobile_norm=normalize_mobile(mobile),
        company_name=company,
        company_core_name=core_name(company) or None,
        status=kwargs.pop("status", "new"),
        created_at=created,
        updated_at=created,
        **kwargs,
    )
    session.add(row)
    session.commit()
    return row


def main() -> int:
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)

    app = create_app()

    def _session():
        session = factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_now] = lambda: NOW

    seed = factory()
    member = Company(
        org_id=ORG, site_id=uuid.uuid4(), name="北京星辰科技有限公司",
        core_name=core_name("北京星辰科技有限公司"), lifecycle_status="active",
        owner_user_id=AGENT, created_at=NOW - timedelta(days=400), updated_at=NOW - timedelta(days=400),
    )
    seed.add(member)
    seed.flush()
    contact = Contact(
        org_id=ORG, site_id=uuid.uuid4(), company_id=member.id, name="演示联系人",
        mobile="13700137000", mobile_norm=normalize_mobile("13700137000"),
        created_at=NOW - timedelta(days=300), updated_at=NOW - timedelta(days=300),
    )
    seed.add(contact)
    seed.commit()
    lead(seed, mobile="13800138000", name="历史线索", days_ago=179, owner_user_id=AGENT)
    lead(seed, mobile="13900139000", name="过期线索", days_ago=181)

    with TestClient(app) as client:
        created = client.post(
            "/api/crm/leads",
            json={"name": "新线索", "mobile": "138 0013 8000", "company_name": "北京星辰科技有限公司"},
            headers=HEADERS,
        )
        hint = created.json()["duplicate_hint"]
        check("AC1", "create.status", 201, created.status_code)
        check("AC1", "hint.score", 100, hint["score"])
        check("AC1", "hint.match_type", "mobile", hint["match_type"])

        expired = client.post(
            "/api/crm/leads",
            json={"name": "过期手机号线索", "mobile": "13900139000"},
            headers=HEADERS,
        )
        check("AC1", "hint@181d", None, expired.json()["duplicate_hint"])
        candidates = client.get(
            f"/api/crm/leads/{expired.json()['lead']['id']}/duplicates", headers=HEADERS
        ).json()["candidates"]
        check("AC1", "candidates@181d", 0, len(candidates))

        member_hit = client.post(
            "/api/crm/leads",
            json={"name": "老会员新需求", "mobile": "13700137000"},
            headers=HEADERS,
        )
        member_hint = member_hit.json()["duplicate_hint"]
        check("AC2", "match_type", "existing_contact", member_hint["match_type"])
        check("AC2", "is_existing_member", True, member_hint["is_existing_member"])
        check("AC2", "contact_id", str(contact.id), member_hint["contact_id"])

        master = lead(seed, name="主记录", status="new")
        duplicate = lead(seed, name="重复记录", status="contacting")
        merged = client.post(
            "/api/crm/leads/merge",
            json={"master_id": str(master.id), "duplicate_ids": [str(duplicate.id)], "confirm": True},
            headers=HEADERS,
        )
        check("AC3", "merge.status", 200, merged.status_code)
        check("AC3", "master.status", "contacting", merged.json()["status"])

        converted_master = lead(seed, name="已转换主记录", status="converted")
        converted = lead(seed, name="已转换重复", status="converted")
        conflict = client.post(
            "/api/crm/leads/merge",
            json={"master_id": str(converted_master.id), "duplicate_ids": [str(converted.id)], "confirm": True},
            headers=HEADERS,
        )
        check("AC4", "merge.status", 409, conflict.status_code)
        check("AC4", "error.code", "converted_lead_immutable", conflict.json()["detail"]["code"])

    seed.close()
    print(f"RESULT: {'PASS' if not FAILED else 'FAIL ' + ', '.join(FAILED)}")
    return 0 if not FAILED else 1


if __name__ == "__main__":
    raise SystemExit(main())