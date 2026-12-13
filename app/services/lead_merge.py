"""Duplicate-lead merge: field retention rules and conflict handling."""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import get_settings
from app.models.crm import Lead, LeadInteraction
from app.services.audit import record_change

PROGRESS_ORDER = ("new", "recycled", "assigned", "contacting", "qualified")
CONVERTED = "converted"
CLOSED_STATUSES = frozenset({CONVERTED, "lost"})
MERGE_SOURCE_PREFIX = "合并来源："


class MergeError(Exception):
    """Domain error carrying the HTTP status the API layer must return."""

    def __init__(self, status_code: int, code: str, message: str, **extra: Any) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra

    def detail(self) -> dict[str, Any]:
        return {"code": self.code, "message": self.message, **self.extra}


@dataclass(frozen=True)
class MergeResult:
    master_id: uuid.UUID
    merged_ids: tuple[uuid.UUID, ...]
    status: str
    owner_user_id: uuid.UUID | None
    initial_score: int
    demand_summary: str | None
    source_detail: str | None
    follow_up_due_at: datetime | None
    interactions_moved: int
    change_logged: bool


def _load_lead(session: Session, org_id: uuid.UUID, lead_id: uuid.UUID, role: str) -> Lead:
    lead = session.scalar(
        select(Lead).where(
            Lead.id == lead_id,
            Lead.org_id == org_id,
            Lead.deleted_at.is_(None),
        )
    )
    if lead is None:
        raise MergeError(404, "lead_not_found", f"{role} lead {lead_id} not found")
    return lead


def _validate(duplicate_ids: list[uuid.UUID], master_id: uuid.UUID) -> list[uuid.UUID]:
    unique: list[uuid.UUID] = []
    for lead_id in duplicate_ids:
        if lead_id == master_id:
            raise MergeError(400, "duplicate_is_master", "a lead cannot be merged into itself")
        if lead_id in unique:
            raise MergeError(400, "duplicate_repeated", f"duplicate id {lead_id} is repeated")
        unique.append(lead_id)
    limit = get_settings().merge_max_duplicates
    if not 1 <= len(unique) <= limit:
        raise MergeError(400, "duplicate_count_out_of_range", f"duplicate_ids must contain 1..{limit} items")
    return unique


def _pick_status(master: Lead, duplicates: list[Lead]) -> str:
    if master.status == CONVERTED:
        return master.status
    ranks = {name: index for index, name in enumerate(PROGRESS_ORDER)}
    best = master.status
    for lead in [master, *duplicates]:
        if ranks.get(lead.status, -1) > ranks.get(best, -1):
            best = lead.status
    return best


def _pick_owner(master: Lead, duplicates: list[Lead]) -> tuple[uuid.UUID | None, datetime | None]:
    if master.owner_user_id:
        return master.owner_user_id, master.owner_assigned_at
    assigned = [lead for lead in duplicates if lead.owner_user_id]
    if not assigned:
        return None, None
    earliest = min(assigned, key=lambda lead: (lead.owner_assigned_at or lead.created_at, str(lead.id)))
    return earliest.owner_user_id, earliest.owner_assigned_at or earliest.created_at


def _merge_demand(master: Lead, duplicates: list[Lead]) -> str | None:
    ordered = sorted([master, *duplicates], key=lambda lead: (lead.created_at, str(lead.id)))
    parts = [lead.demand_summary.strip() for lead in ordered if lead.demand_summary and lead.demand_summary.strip()]
    return "；".join(parts) if parts else None


def _merge_source_detail(master: Lead, duplicates: list[Lead]) -> str:
    sources: list[str] = []
    for lead in sorted(duplicates, key=lambda item: (item.created_at, str(item.id))):
        label = lead.source or "unknown"
        if label not in sources:
            sources.append(label)
    base = master.source_detail or ""
    previous: list[str] = []
    if MERGE_SOURCE_PREFIX in base:
        head, _, tail = base.partition(MERGE_SOURCE_PREFIX)
        previous = [item for item in tail.split("、") if item]
        base = head.rstrip("；")
    for item in previous:
        if item not in sources:
            sources.append(item)
    merged = MERGE_SOURCE_PREFIX + "、".join(sources)
    return f"{base}；{merged}" if base else merged


def _earliest_follow_up(master: Lead, duplicates: list[Lead]) -> datetime | None:
    due = [
        lead.follow_up_due_at
        for lead in [master, *duplicates]
        if lead.follow_up_due_at is not None and lead.status not in CLOSED_STATUSES
    ]
    return min(due) if due else None


def merge_leads(
    session: Session,
    *,
    org_id: uuid.UUID,
    master_id: uuid.UUID,
    duplicate_ids: list[uuid.UUID],
    actor_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> MergeResult:
    """Merge duplicates into master following the retention rules from the ticket."""
    now = now or utcnow()
    unique_ids = _validate(duplicate_ids, master_id)
    master = _load_lead(session, org_id, master_id, "master")
    duplicates = [_load_lead(session, org_id, lead_id, "duplicate") for lead_id in unique_ids]

    converted = [lead for lead in duplicates if lead.status == CONVERTED]
    if converted:
        raise MergeError(
            409,
            "converted_lead_immutable",
            "converted lead can only be a master record",
            lead_id=str(converted[0].id),
        )

    new_status = _pick_status(master, duplicates)
    owner_user_id, owner_assigned_at = _pick_owner(master, duplicates)
    initial_score = max([master.initial_score, *(lead.initial_score for lead in duplicates)])
    demand_summary = _merge_demand(master, duplicates)
    source_detail = _merge_source_detail(master, duplicates)
    follow_up_due_at = _earliest_follow_up(master, duplicates)

    moved = session.execute(
        update(LeadInteraction)
        .where(
            LeadInteraction.org_id == org_id,
            LeadInteraction.lead_id.in_(unique_ids),
            LeadInteraction.deleted_at.is_(None),
        )
        .values(lead_id=master.id, updated_at=now)
    ).rowcount or 0

    for lead in duplicates:
        lead.merged_into_id = master.id
        lead.deleted_at = now
        lead.updated_at = now

    master.status = new_status
    master.owner_user_id = owner_user_id
    master.owner_assigned_at = owner_assigned_at
    master.initial_score = initial_score
    master.demand_summary = demand_summary
    master.source_detail = source_detail
    master.follow_up_due_at = follow_up_due_at
    master.updated_at = now

    logged = record_change(
        session,
        org_id=org_id,
        entity_type="lead",
        entity_id=master.id,
        action="merge",
        actor_id=actor_id,
        payload={
            "master_id": str(master.id),
            "merged_ids": [str(lead.id) for lead in duplicates],
            "status": new_status,
            "owner_user_id": str(owner_user_id) if owner_user_id else None,
            "interactions_moved": moved,
        },
        now=now,
    )

    return MergeResult(
        master_id=master.id,
        merged_ids=tuple(lead.id for lead in duplicates),
        status=new_status,
        owner_user_id=owner_user_id,
        initial_score=initial_score,
        demand_summary=demand_summary,
        source_detail=source_detail,
        follow_up_due_at=follow_up_due_at,
        interactions_moved=moved,
        change_logged=logged,
    )