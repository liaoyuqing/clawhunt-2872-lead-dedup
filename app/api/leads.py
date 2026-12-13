"""HTTP surface for lead dedup and merge."""
from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.clock import get_now
from app.core.db import get_session
from app.iam.stub import Principal, require_perm
from app.models.crm import Lead
from app.schemas.lead import (
    CandidateOut,
    DuplicatesResponse,
    HintOut,
    LeadCreate,
    LeadCreateResponse,
    LeadOut,
    MergeRequest,
    MergeResponse,
)
from app.services.lead_merge import MergeError, merge_leads
from app.services.lead_service import create_lead
from crm.dedup.lead import build_hint, find_duplicates

router = APIRouter(prefix="/api/crm/leads", tags=["crm-leads"])


def _get_live_lead(session: Session, org_id: uuid.UUID, lead_id: uuid.UUID) -> Lead:
    lead = session.scalar(
        select(Lead).where(Lead.id == lead_id, Lead.org_id == org_id, Lead.deleted_at.is_(None))
    )
    if lead is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "lead_not_found", "message": f"lead {lead_id} not found"},
        )
    return lead


@router.post("", response_model=LeadCreateResponse, status_code=status.HTTP_201_CREATED)
def create_manual_lead(
    payload: LeadCreate,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_perm("crm.lead.create")),
    now: datetime = Depends(get_now),
) -> LeadCreateResponse:
    """Manual creation: never blocked, duplicate_hint is attached for the operator."""
    lead, hint = create_lead(session, payload, principal, now=now, source="manual")
    session.commit()
    return LeadCreateResponse(
        lead=LeadOut.model_validate(lead),
        duplicate_hint=HintOut.model_validate(hint) if hint else None,
    )


@router.post("/intake", response_model=LeadCreateResponse, status_code=status.HTTP_201_CREATED)
def create_intake_lead(
    payload: LeadCreate,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_perm("crm.lead.create")),
    now: datetime = Depends(get_now),
) -> LeadCreateResponse:
    """Intake channel: same rules, source recorded as intake unless the caller sets one."""
    lead, hint = create_lead(session, payload, principal, now=now, source=payload.source or "intake")
    session.commit()
    return LeadCreateResponse(
        lead=LeadOut.model_validate(lead),
        duplicate_hint=HintOut.model_validate(hint) if hint else None,
    )


@router.get("/{lead_id}/duplicates", response_model=DuplicatesResponse)
def list_duplicates(
    lead_id: uuid.UUID,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_perm("crm.lead.read")),
    now: datetime = Depends(get_now),
) -> DuplicatesResponse:
    lead = _get_live_lead(session, principal.org_id, lead_id)
    result = find_duplicates(session, lead, now=now)
    return DuplicatesResponse(
        lead_id=lead.id,
        is_existing_member=result.is_existing_member,
        contact_id=result.contact_id,
        company_id=result.contact_company_id,
        candidates=[CandidateOut.model_validate(item) for item in result.candidates],
    )


@router.post("/merge", response_model=MergeResponse)
def merge_duplicate_leads(
    payload: MergeRequest,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_perm("crm.lead.merge")),
    now: datetime = Depends(get_now),
) -> MergeResponse:
    if payload.confirm is not True:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "confirm_required", "message": "confirm must be true"},
        )
    try:
        result = merge_leads(
            session,
            org_id=principal.org_id,
            master_id=payload.master_id,
            duplicate_ids=payload.duplicate_ids,
            actor_id=principal.user_id,
            now=now,
        )
        session.commit()
    except MergeError as exc:
        session.rollback()
        raise HTTPException(status_code=exc.status_code, detail=exc.detail()) from exc
    return MergeResponse(
        master_id=result.master_id,
        merged_ids=list(result.merged_ids),
        status=result.status,
        owner_user_id=result.owner_user_id,
        initial_score=result.initial_score,
        demand_summary=result.demand_summary,
        source_detail=result.source_detail,
        follow_up_due_at=result.follow_up_due_at,
        interactions_moved=result.interactions_moved,
        change_logged=result.change_logged,
    )


@router.get("/{lead_id}", response_model=LeadOut)
def get_lead(
    lead_id: uuid.UUID,
    session: Session = Depends(get_session),
    principal: Principal = Depends(require_perm("crm.lead.read")),
) -> LeadOut:
    return LeadOut.model_validate(_get_live_lead(session, principal.org_id, lead_id))