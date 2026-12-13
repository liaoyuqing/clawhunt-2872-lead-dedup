"""PostgreSQL 16 integration: pg_trgm similarity and the SQL dedup branch."""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models import Base
from app.models.crm import Lead
from app.services.lead_merge import merge_leads
from crm.dedup.company import core_name
from crm.dedup.lead import find_duplicates
from crm.dedup.text import normalize_mobile, trigram_similarity

DSN = os.getenv("CRM_TEST_PG_DSN")
pytestmark = pytest.mark.skipif(not DSN, reason="CRM_TEST_PG_DSN not set: PostgreSQL branch skipped")

ORG = uuid.UUID("11111111-1111-1111-1111-111111111111")
NOW = datetime(2026, 12, 1, 9, 0, 0)

PAIRS = [
    ("北京星辰科技有限公司", "北京星辰科技"),
    ("北京星辰科技有限公司", "上海云帆数据服务有限公司"),
    ("深圳市前海智联科技发展有限公司", "深圳市前海智联科技发展有限公司南山分部"),
    ("杭州蓝湾文化传媒有限公司", "杭州蓝湾文化传播有限公司"),
    ("成都天府绿道文旅有限公司", "成都天府绿道文旅有限公司"),
]


@pytest.fixture(scope="module")
def pg_engine():
    engine = create_engine(DSN, future=True)
    with engine.begin() as conn:
        conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield engine
    Base.metadata.drop_all(engine)
    engine.dispose()


@pytest.fixture()
def pg_session(pg_engine):
    factory = sessionmaker(bind=pg_engine, expire_on_commit=False, future=True)
    session = factory()
    session.execute(
        text("TRUNCATE crm_lead_interaction, crm_lead, crm_contact, crm_company, crm_change_log CASCADE")
    )
    session.commit()
    try:
        yield session
    finally:
        session.close()


def test_python_trigram_matches_pg_trgm(pg_engine):
    with pg_engine.connect() as conn:
        for left, right in PAIRS:
            sql_value = conn.execute(
                text("select similarity(lower(:left), lower(:right))"),
                {"left": left, "right": right},
            ).scalar()
            python_value = trigram_similarity(left.casefold(), right.casefold())
            assert abs(float(sql_value) - python_value) < 1e-6, (left, right, sql_value, python_value)


def _lead(session, *, mobile: str, company: str, days_ago: int, status: str = "new") -> Lead:
    created = NOW - timedelta(days=days_ago)
    lead = Lead(
        org_id=ORG,
        site_id=uuid.uuid4(),
        name="PG 测试线索",
        mobile=mobile,
        mobile_norm=normalize_mobile(mobile),
        company_name=company,
        company_core_name=core_name(company) or None,
        status=status,
        initial_score=0,
        created_at=created,
        updated_at=created,
    )
    session.add(lead)
    session.commit()
    return lead


def test_dedup_and_merge_use_the_postgres_branch(pg_session):
    probe = _lead(pg_session, mobile="13800138000", company="深圳市前海智联科技发展有限公司", days_ago=0)
    inside = _lead(pg_session, mobile="13800138000", company="北京星辰科技有限公司", days_ago=180)
    outside = _lead(pg_session, mobile="13800138000", company="北京星辰科技有限公司", days_ago=181)
    similar = _lead(
        pg_session, mobile="13700137000",
        company="深圳市前海智联科技发展有限公司南山分部", days_ago=5,
    )
    result = find_duplicates(pg_session, probe, now=NOW)
    scores = {candidate.lead_id: candidate.score for candidate in result.candidates}
    assert scores == {inside.id: 100, similar.id: 70}
    assert outside.id not in scores

    master = _lead(pg_session, mobile="13600136000", company="成都天府绿道文旅有限公司", days_ago=1)
    duplicate = _lead(pg_session, mobile="13500135000", company="成都天府绿道文旅有限公司", days_ago=2, status="contacting")
    merged = merge_leads(
        pg_session, org_id=ORG, master_id=master.id, duplicate_ids=[duplicate.id], now=NOW
    )
    pg_session.commit()
    pg_session.expire_all()
    assert merged.status == "contacting"
    stored = pg_session.get(Lead, duplicate.id)
    assert stored.deleted_at is not None and stored.merged_into_id == master.id