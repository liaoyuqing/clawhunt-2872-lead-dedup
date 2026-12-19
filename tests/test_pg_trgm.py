"""PostgreSQL 16 integration: pg_trgm similarity and the SQL dedup branch.

With CRM_TEST_PG_DSN set, tests/conftest.py runs the whole suite on one shared
PostgreSQL 16 engine whose schema is built by ``alembic upgrade head``. These
two tests use that same engine and session (no create_all, drop_all or extra
engine of their own). In the default SQLite fast path they are skipped.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta

import pytest
from sqlalchemy import text

from app.models.crm import Lead
from app.services.lead_merge import merge_leads
from crm.dedup.company import core_name
from crm.dedup.lead import find_duplicates
from crm.dedup.text import normalize_mobile, trigram_similarity

pytestmark = pytest.mark.skipif(
    not os.getenv("CRM_TEST_PG_DSN"),
    reason="CRM_TEST_PG_DSN not set: SQLite fast path skips PostgreSQL-only tests",
)

ORG = uuid.UUID("11111111-1111-1111-1111-111111111111")
NOW = datetime(2026, 12, 1, 9, 0, 0)

PAIRS = [
    ("北京星辰科技有限公司", "北京星辰科技"),
    ("北京星辰科技有限公司", "上海云帆数据服务有限公司"),
    ("深圳市前海智联科技发展有限公司", "深圳市前海智联科技发展有限公司南山分部"),
    ("杭州蓝湾文化传媒有限公司", "杭州蓝湾文化传播有限公司"),
    ("成都天府绿道文旅有限公司", "成都天府绿道文旅有限公司"),
]


def test_python_trigram_matches_pg_trgm(pg_engine):
    # pg_engine is the session-wide engine from tests/conftest.py: PostgreSQL 16
    # schema created by Alembic, never by Base.metadata.create_all.
    assert pg_engine is not None
    assert pg_engine.dialect.name == "postgresql"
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


def test_dedup_and_merge_use_the_postgres_branch(db):
    # Same shared PostgreSQL 16 session every other test gets (truncated rows,
    # Alembic-owned schema); find_duplicates must take its PostgreSQL SQL branch.
    assert db.get_bind().dialect.name == "postgresql"
    probe = _lead(db, mobile="13800138000", company="深圳市前海智联科技发展有限公司", days_ago=0)
    inside = _lead(db, mobile="13800138000", company="北京星辰科技有限公司", days_ago=180)
    outside = _lead(db, mobile="13800138000", company="北京星辰科技有限公司", days_ago=181)
    similar = _lead(
        db, mobile="13700137000",
        company="深圳市前海智联科技发展有限公司南山分部", days_ago=5,
    )
    result = find_duplicates(db, probe, now=NOW)
    scores = {candidate.lead_id: candidate.score for candidate in result.candidates}
    assert scores == {inside.id: 100, similar.id: 70}
    assert outside.id not in scores

    master = _lead(db, mobile="13600136000", company="成都天府绿道文旅有限公司", days_ago=1)
    duplicate = _lead(db, mobile="13500135000", company="成都天府绿道文旅有限公司", days_ago=2, status="contacting")
    merged = merge_leads(
        db, org_id=ORG, master_id=master.id, duplicate_ids=[duplicate.id], now=NOW
    )
    db.commit()
    db.expire_all()
    assert merged.status == "contacting"
    stored = db.get(Lead, duplicate.id)
    assert stored.deleted_at is not None and stored.merged_into_id == master.id
