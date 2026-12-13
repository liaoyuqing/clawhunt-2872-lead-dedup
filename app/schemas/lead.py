"""Request and response models for the lead endpoints."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

LeadStatus = Literal["new", "recycled", "assigned", "contacting", "qualified", "converted", "lost"]
MatchType = Literal["mobile", "core_name", "company_name", "existing_contact"]


class LeadCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    mobile: str | None = Field(default=None, max_length=32)
    company_name: str | None = Field(default=None, max_length=200)
    demand_summary: str | None = Field(default=None, max_length=2000)
    initial_score: int = Field(default=0, ge=0, le=100)
    source: str | None = Field(default=None, max_length=32)
    status: LeadStatus = "new"
    owner_user_id: uuid.UUID | None = None


class LeadOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    org_id: uuid.UUID
    site_id: uuid.UUID
    name: str
    mobile: str | None
    company_name: str | None
    status: LeadStatus
    owner_user_id: uuid.UUID | None
    initial_score: int
    demand_summary: str | None
    source: str | None
    source_detail: str | None
    follow_up_due_at: datetime | None
    merged_into_id: uuid.UUID | None
    created_at: datetime
    updated_at: datetime
    deleted_at: datetime | None


class HintOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    lead_id: uuid.UUID | None
    match_type: MatchType
    score: int
    owner_user_id: uuid.UUID | None
    is_existing_member: bool
    contact_id: uuid.UUID | None = None
    company_id: uuid.UUID | None = None


class LeadCreateResponse(BaseModel):
    lead: LeadOut
    duplicate_hint: HintOut | None


class CandidateOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    lead_id: uuid.UUID
    match_type: MatchType
    score: int
    owner_user_id: uuid.UUID | None
    is_existing_member: bool
    contact_id: uuid.UUID | None
    company_id: uuid.UUID | None
    created_at: datetime


class DuplicatesResponse(BaseModel):
    lead_id: uuid.UUID
    is_existing_member: bool
    contact_id: uuid.UUID | None
    company_id: uuid.UUID | None
    candidates: list[CandidateOut]


class MergeRequest(BaseModel):
    master_id: uuid.UUID
    duplicate_ids: list[uuid.UUID] = Field(min_length=1, max_length=10)
    confirm: bool = False


class MergeResponse(BaseModel):
    master_id: uuid.UUID
    merged_ids: list[uuid.UUID]
    status: LeadStatus
    owner_user_id: uuid.UUID | None
    initial_score: int
    demand_summary: str | None
    source_detail: str | None
    follow_up_due_at: datetime | None
    interactions_moved: int
    change_logged: bool