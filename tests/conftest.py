"""Shared fixtures: frozen clock, database and the AC evidence log.

Database mode is chosen once per test session:
* CRM_TEST_PG_DSN unset - each test gets its own in-memory SQLite engine
  (the local fast path); the two PostgreSQL-only tests are skipped.
* CRM_TEST_PG_DSN set - the whole suite (HTTP client, db and service tests)
  shares one PostgreSQL 16 engine whose schema is built by
  `alembic upgrade head`; business rows are truncated between tests and
  alembic_version is kept.
"""
from __future__ import annotations

import os
import uuid
from datetime import datetime, timedelta
from pathlib import Path

os.environ.setdefault("CRM_DATABASE_URL", "sqlite+pysqlite:///:memory:")
os.environ.setdefault("CRM_LEAD_DEDUP_DAYS", "180")
os.environ.setdefault("CRM_AUDIT_CHANNEL", "table")

import pytest  # noqa: E402
from alembic import command as alembic_command  # noqa: E402
from alembic.config import Config as AlembicConfig  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.engine import Engine  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402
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
OTHER_ORG = uuid.UUID("99999999-9999-9999-9999-999999999999")
AGENT_A = uuid.UUID("aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa")
AGENT_B = uuid.UUID("bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb")
ACTOR = uuid.UUID("22222222-2222-2222-2222-222222222222")
PERMS = "crm.lead.create,crm.lead.read,crm.lead.merge"
HEADERS = {"X-User-Id": str(ACTOR), "X-Org-Id": str(ORG), "X-Perms": PERMS}

REPO_ROOT = Path(__file__).resolve().parents[1]
AC_LOG = REPO_ROOT / "docs" / "checks" / "ac-states.log"
PG_DSN = (os.getenv("CRM_TEST_PG_DSN") or "").strip()
EVIDENCE_LOG = "evidence/pytest-postgres.log" if PG_DSN else "evidence/pytest.log"
POSTGRES_BUSINESS_TABLES = (
    "crm_lead_interaction",
    "crm_lead",
    "crm_contact",
    "crm_company",
    "crm_change_log",
)
TRUNCATE_POSTGRES_SQL = (
    "TRUNCATE " + ", ".join(POSTGRES_BUSINESS_TABLES) + " RESTART IDENTITY CASCADE"
)


def _upgrade_postgres_schema(dsn: str) -> None:
    """Build the PostgreSQL schema with the project's own Alembic migration.

    `alembic upgrade head` creates pg_trgm, the five business tables, their
    indexes and alembic_version. Base.metadata.create_all is never used on
    PostgreSQL: the suite must run against exactly what production deploys.
    CRM_DATABASE_URL is pointed at the test DSN for the duration of the call
    (migrations/env.py reads it) and restored afterwards.
    """
    previous_database_url = os.environ.get("CRM_DATABASE_URL")
    os.environ["CRM_DATABASE_URL"] = dsn
    try:
        config = AlembicConfig(str(REPO_ROOT / "alembic.ini"))
        script_location = str(REPO_ROOT / "migrations").replace("%", "%%")
        config.set_main_option("script_location", script_location)
        alembic_command.upgrade(config, "head")
    finally:
        if previous_database_url is None:
            os.environ.pop("CRM_DATABASE_URL", None)
        else:
            os.environ["CRM_DATABASE_URL"] = previous_database_url


def _truncate_postgres(engine: Engine) -> None:
    """Empty the business tables between tests; alembic_version is kept."""
    with engine.begin() as connection:
        connection.execute(text(TRUNCATE_POSTGRES_SQL))


def pytest_report_header(config):
    """Print the database mode in pytest's own header so every run is self-describing."""
    if not PG_DSN:
        return "database: SQLite in-memory, one fresh engine per test; PostgreSQL-only tests skipped"
    mode = (
        "database: PostgreSQL 16 - CRM_TEST_PG_DSN set, all tests share one engine, "
        "schema via alembic upgrade head, TRUNCATE per test (alembic_version kept)"
    )
    probe = create_engine(PG_DSN, pool_pre_ping=True, future=True)
    try:
        with probe.connect() as connection:
            server_version = connection.execute(text("SHOW server_version")).scalar_one()
            encoding = connection.execute(text("SHOW server_encoding")).scalar_one()
            locale = connection.execute(
                text("SELECT datcollate, datctype FROM pg_database WHERE datname = current_database()")
            ).one()
    except Exception as exc:  # surfaced without hiding the fixture error that follows
        return f"{mode}; metadata probe failed: {type(exc).__name__}"
    finally:
        probe.dispose()
    return f"{mode}; server {server_version}, encoding={encoding}, lc_collate={locale[0]}, lc_ctype={locale[1]}"


class AcLog:
    """Collects AC evidence rows and writes docs/checks/ac-states.log at the end."""

    def __init__(self) -> None:
        self.rows: list[tuple[str, str, str, str, str]] = []

    def check(self, ac: str, item: str, expected, actual, evidence: str | None = None) -> None:
        if actual != expected:
            raise AssertionError(f"{ac} {item}: expected {expected!r}, got {actual!r}")
        self.rows.append((ac, item, str(expected), str(actual), evidence or EVIDENCE_LOG))

    def close(self, ac: str, item: str, expected: float, actual: float, evidence: str | None = None) -> None:
        if abs(actual - expected) > 1e-9:
            raise AssertionError(f"{ac} {item}: expected {expected!r}, got {actual!r}")
        self.rows.append((ac, item, f"{expected:.4f}", f"{actual:.4f}", evidence or EVIDENCE_LOG))

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = [
            "# AC state log, generated by the pytest run; every row is asserted in a test.",
            "# AC | item | expected | actual | evidence",
        ]
        lines += [" | ".join(row) for row in self.rows]
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture(scope="session")
def aclog() -> AcLog:
    log = AcLog()
    yield log
    log.write(AC_LOG)


@pytest.fixture()
def session_factory(pg_engine):
    if pg_engine is not None:
        # PostgreSQL 16 full-suite mode: every test borrows the one engine
        # that Alembic prepared; only the business rows are reset per test.
        _truncate_postgres(pg_engine)
        factory = sessionmaker(bind=pg_engine, expire_on_commit=False, future=True)
        yield factory
        _truncate_postgres(pg_engine)
        return
    engine = create_engine(
        "sqlite+pysqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    try:
        yield factory
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


@pytest.fixture(scope="session")
def pg_engine():
    """Shared PostgreSQL 16 engine for the whole suite; None in SQLite mode.

    Created once per session. With CRM_TEST_PG_DSN set, the schema comes from
    `alembic upgrade head` and every test fixture (client, db, session_factory
    and tests/test_pg_trgm.py) uses this same engine.
    """
    if not PG_DSN:
        yield None
        return
    engine = create_engine(PG_DSN, pool_pre_ping=True, future=True)
    try:
        _upgrade_postgres_schema(PG_DSN)
        _truncate_postgres(engine)
        yield engine
    finally:
        engine.dispose()


@pytest.fixture()
def db(session_factory) -> Session:
    session = session_factory()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(session_factory):
    app = create_app()

    def _session():
        session = session_factory()
        try:
            yield session
        finally:
            session.close()

    app.dependency_overrides[get_session] = _session
    app.dependency_overrides[get_now] = lambda: NOW
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def lead_factory(
    db: Session,
    *,
    mobile: str | None = None,
    company: str | None = None,
    days_ago: int = 0,
    status: str = "new",
    owner: uuid.UUID | None = None,
    assigned_days_ago: int | None = None,
    initial_score: int = 0,
    demand: str | None = None,
    source: str = "manual",
    source_detail: str | None = None,
    follow_up_in_days: int | None = None,
    org: uuid.UUID = ORG,
    name: str = "测试线索",
    deleted: bool = False,
    created_at: datetime | None = None,
) -> Lead:
    created = created_at or (NOW - timedelta(days=days_ago))
    lead = Lead(
        org_id=org,
        site_id=uuid.uuid4(),
        name=name,
        mobile=mobile,
        mobile_norm=normalize_mobile(mobile),
        company_name=company,
        company_core_name=core_name(company) or None,
        status=status,
        owner_user_id=owner,
        owner_assigned_at=(
            NOW - timedelta(days=assigned_days_ago) if owner and assigned_days_ago is not None else (NOW if owner else None)
        ),
        initial_score=initial_score,
        demand_summary=demand,
        source=source,
        source_detail=source_detail,
        follow_up_due_at=(NOW + timedelta(days=follow_up_in_days) if follow_up_in_days is not None else None),
        created_at=created,
        updated_at=created,
        deleted_at=created if deleted else None,
    )
    db.add(lead)
    db.commit()
    return lead


def company_factory(
    db: Session,
    *,
    name: str = "北京星辰科技有限公司",
    lifecycle: str = "active",
    owner: uuid.UUID | None = None,
    org: uuid.UUID = ORG,
) -> Company:
    company = Company(
        org_id=org,
        site_id=uuid.uuid4(),
        name=name,
        core_name=core_name(name),
        lifecycle_status=lifecycle,
        owner_user_id=owner,
        created_at=NOW - timedelta(days=400),
        updated_at=NOW - timedelta(days=400),
    )
    db.add(company)
    db.commit()
    return company


def contact_factory(
    db: Session,
    *,
    company: Company,
    mobile: str = "13800138000",
    name: str = "测试联系人",
) -> Contact:
    contact = Contact(
        org_id=company.org_id,
        site_id=uuid.uuid4(),
        company_id=company.id,
        name=name,
        mobile=mobile,
        mobile_norm=normalize_mobile(mobile),
        created_at=NOW - timedelta(days=300),
        updated_at=NOW - timedelta(days=300),
    )
    db.add(contact)
    db.commit()
    return contact
