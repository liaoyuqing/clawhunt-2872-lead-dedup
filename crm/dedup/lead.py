"""Lead duplicate detection: window, scoring and hint construction.

Rules (see README table):
* only leads created within CRM_LEAD_DEDUP_DAYS and not soft-deleted are compared;
* same normalised mobile -> 100;
* same enterprise core name -> 90;
* enterprise name pg_trgm similarity >= CRM_LEAD_TRGM_THRESHOLD -> 70;
* a mobile that already belongs to a contact returns match_type=existing_contact;
* the contact/company lifecycle active|at_risk raises is_existing_member.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import get_settings
from app.models.crm import Company, Contact, Lead
from crm.dedup.company import core_name
from crm.dedup.text import normalize_mobile, trigram_similarity

MOBILE_SCORE = 100
CORE_NAME_SCORE = 90
NAME_SIMILARITY_SCORE = 70
MEMBER_LIFECYCLE = frozenset({"active", "at_risk"})
MATCH_MOBILE = "mobile"
MATCH_CORE_NAME = "core_name"
MATCH_COMPANY_NAME = "company_name"
MATCH_EXISTING_CONTACT = "existing_contact"


@dataclass(frozen=True)
class LeadCandidate:
    lead_id: uuid.UUID
    match_type: str
    score: int
    owner_user_id: uuid.UUID | None
    is_existing_member: bool
    created_at: datetime
    contact_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DuplicateHint:
    lead_id: uuid.UUID | None
    match_type: str
    score: int
    owner_user_id: uuid.UUID | None
    is_existing_member: bool
    contact_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None


@dataclass(frozen=True)
class DedupResult:
    candidates: tuple[LeadCandidate, ...]
    contact_id: uuid.UUID | None = None
    contact_company_id: uuid.UUID | None = None
    company_owner_user_id: uuid.UUID | None = None
    is_existing_member: bool = False


def dedup_window_start(now: datetime, days: int) -> datetime:
    return now - timedelta(days=days)


def _dialect(session: Session) -> str:
    return session.get_bind().dialect.name


def score_pair(
    left_mobile: str | None,
    right_mobile: str | None,
    left_core: str | None,
    right_core: str | None,
    name_similarity: float,
    threshold: float = 0.7,
) -> tuple[str, int] | None:
    """Return (match_type, score) for one candidate pair, or None."""
    if left_mobile and right_mobile and left_mobile == right_mobile:
        return MATCH_MOBILE, MOBILE_SCORE
    if left_core and right_core and left_core == right_core:
        return MATCH_CORE_NAME, CORE_NAME_SCORE
    if name_similarity >= threshold:
        return MATCH_COMPANY_NAME, NAME_SIMILARITY_SCORE
    return None


def _window_leads(
    session: Session, lead: Lead, now: datetime, days: int
) -> list[tuple[Lead, float]]:
    probe = (lead.company_name or "").casefold()
    conditions = [
        Lead.org_id == lead.org_id,
        Lead.deleted_at.is_(None),
        Lead.id != lead.id,
        Lead.created_at >= dedup_window_start(now, days),
    ]
    if _dialect(session) == "postgresql":
        sim = func.similarity(func.lower(func.coalesce(Lead.company_name, "")), probe)
        rows = session.execute(select(Lead, sim).where(*conditions).order_by(Lead.created_at))
        return [(row[0], float(row[1])) for row in rows]
    rows_sqlite = session.scalars(select(Lead).where(*conditions).order_by(Lead.created_at))
    return [
        (item, trigram_similarity((item.company_name or "").casefold(), probe))
        for item in rows_sqlite
    ]


def _matched_contact(session: Session, lead: Lead) -> tuple[Contact, Company] | None:
    if not lead.mobile_norm:
        return None
    row = session.execute(
        select(Contact, Company)
        .join(Company, Contact.company_id == Company.id)
        .where(
            Contact.org_id == lead.org_id,
            Contact.deleted_at.is_(None),
            Contact.mobile_norm == lead.mobile_norm,
            Company.deleted_at.is_(None),
        )
        .order_by(Contact.created_at)
    ).first()
    return (row[0], row[1]) if row else None


def _matched_companies(session: Session, lead: Lead, threshold: float) -> list[Company]:
    if not lead.company_name:
        return []
    probe_core = lead.company_core_name or core_name(lead.company_name)
    probe_name = (lead.company_name or "").casefold()
    conditions = [Company.org_id == lead.org_id, Company.deleted_at.is_(None)]
    if _dialect(session) == "postgresql":
        sim = func.similarity(func.lower(func.coalesce(Company.name, "")), probe_name)
        rows = session.execute(select(Company, sim).where(*conditions))
        scored = [(row[0], float(row[1])) for row in rows]
    else:
        scored = [
            (company, trigram_similarity((company.name or "").casefold(), probe_name))
            for company in session.scalars(select(Company).where(*conditions))
        ]
    return [
        company
        for company, similarity in scored
        if (company.core_name and company.core_name == probe_core) or similarity >= threshold
    ]


def find_duplicates(
    session: Session,
    lead: Lead,
    *,
    now: datetime | None = None,
    days: int | None = None,
    threshold: float | None = None,
) -> DedupResult:
    """Compare one lead against the live window and the member directory."""
    settings = get_settings()
    now = now or utcnow()
    days = settings.lead_dedup_days if days is None else days
    threshold = settings.name_trgm_threshold if threshold is None else threshold

    probe_core = lead.company_core_name or core_name(lead.company_name)
    contact = _matched_contact(session, lead)
    contact_company = contact[1] if contact else None
    companies = _matched_companies(session, lead, threshold)
    member_companies = [c for c in companies if c.lifecycle_status in MEMBER_LIFECYCLE]
    is_member = bool(contact_company and contact_company.lifecycle_status in MEMBER_LIFECYCLE) or bool(member_companies)

    candidates: list[LeadCandidate] = []
    for candidate, similarity in _window_leads(session, lead, now, days):
        scored = score_pair(
            lead.mobile_norm,
            candidate.mobile_norm,
            probe_core,
            candidate.company_core_name,
            similarity,
            threshold,
        )
        if not scored:
            continue
        match_type, score = scored
        candidates.append(
            LeadCandidate(
                lead_id=candidate.id,
                match_type=match_type,
                score=score,
                owner_user_id=candidate.owner_user_id,
                is_existing_member=is_member,
                created_at=candidate.created_at,
                contact_id=contact[0].id if contact else None,
                company_id=(
                    contact_company.id
                    if contact_company
                    else (companies[0].id if companies else None)
                ),
            )
        )

    candidates.sort(key=lambda item: (-item.score, item.created_at, str(item.lead_id)))
    return DedupResult(
        candidates=tuple(candidates),
        contact_id=contact[0].id if contact else None,
        contact_company_id=contact_company.id if contact_company else None,
        company_owner_user_id=(
            contact_company.owner_user_id
            if contact_company
            else (companies[0].owner_user_id if companies else None)
        ),
        is_existing_member=is_member,
    )


def build_hint(result: DedupResult) -> DuplicateHint | None:
    """Collapse the best candidate plus contact/member facts into duplicate_hint."""
    best = result.candidates[0] if result.candidates else None
    if result.contact_id:
        return DuplicateHint(
            lead_id=best.lead_id if best else None,
            match_type=MATCH_EXISTING_CONTACT,
            score=MOBILE_SCORE,
            owner_user_id=(best.owner_user_id if best else result.company_owner_user_id),
            is_existing_member=result.is_existing_member,
            contact_id=result.contact_id,
            company_id=result.contact_company_id,
        )
    if best is None:
        return None
    return DuplicateHint(
        lead_id=best.lead_id,
        match_type=best.match_type,
        score=best.score,
        owner_user_id=best.owner_user_id,
        is_existing_member=result.is_existing_member,
        contact_id=None,
        company_id=best.company_id,
    )