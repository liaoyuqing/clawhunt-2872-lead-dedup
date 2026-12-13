"""Create/intake lead flow: persist first, then compute the duplicate hint."""
from __future__ import annotations

from datetime import datetime

from sqlalchemy.orm import Session

from app.iam.stub import Principal
from app.models.crm import Lead
from app.schemas.lead import LeadCreate
from crm.dedup.company import core_name
from crm.dedup.lead import DuplicateHint, build_hint, find_duplicates
from crm.dedup.text import normalize_mobile


def _new_lead(payload: LeadCreate, principal: Principal, now: datetime, source: str | None) -> Lead:
    return Lead(
        org_id=principal.org_id,
        name=payload.name,
        mobile=payload.mobile,
        mobile_norm=normalize_mobile(payload.mobile),
        company_name=payload.company_name,
        company_core_name=core_name(payload.company_name) or None,
        status=payload.status,
        owner_user_id=payload.owner_user_id,
        owner_assigned_at=now if payload.owner_user_id else None,
        initial_score=payload.initial_score,
        demand_summary=payload.demand_summary,
        source=source or payload.source or "manual",
        created_by=principal.user_id,
        created_at=now,
        updated_at=now,
    )


def create_lead(
    session: Session,
    payload: LeadCreate,
    principal: Principal,
    *,
    now: datetime,
    source: str | None = None,
) -> tuple[Lead, DuplicateHint | None]:
    lead = _new_lead(payload, principal, now, source)
    session.add(lead)
    session.flush()
    hint = build_hint(find_duplicates(session, lead, now=now))
    return lead, hint