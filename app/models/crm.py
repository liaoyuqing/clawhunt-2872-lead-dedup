"""CRM entities touched by lead deduplication and merging."""
from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, String, Text, Uuid
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TenantMixin


class Company(Base, TenantMixin):
    __tablename__ = "crm_company"

    name: Mapped[str] = mapped_column(String(200), nullable=False)
    core_name: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    lifecycle_status: Mapped[str] = mapped_column(String(16), nullable=False, default="prospect", index=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True)


class Contact(Base, TenantMixin):
    __tablename__ = "crm_contact"

    company_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("crm_company.id"), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    mobile: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mobile_norm: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)


class Lead(Base, TenantMixin):
    __tablename__ = "crm_lead"

    name: Mapped[str] = mapped_column(String(64), nullable=False)
    mobile: Mapped[str | None] = mapped_column(String(32), nullable=True)
    mobile_norm: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    company_name: Mapped[str | None] = mapped_column(String(200), nullable=True)
    company_core_name: Mapped[str | None] = mapped_column(String(200), nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="new", index=True)
    owner_user_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)
    owner_assigned_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    initial_score: Mapped[int] = mapped_column(nullable=False, default=0)
    demand_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    source: Mapped[str | None] = mapped_column(String(32), nullable=True)
    source_detail: Mapped[str | None] = mapped_column(String(500), nullable=True)
    follow_up_due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    merged_into_id: Mapped[uuid.UUID | None] = mapped_column(Uuid(as_uuid=True), nullable=True, index=True)


class LeadInteraction(Base, TenantMixin):
    __tablename__ = "crm_lead_interaction"

    lead_id: Mapped[uuid.UUID] = mapped_column(Uuid(as_uuid=True), ForeignKey("crm_lead.id"), nullable=False, index=True)
    channel: Mapped[str] = mapped_column(String(16), nullable=False, default="note")
    content: Mapped[str] = mapped_column(Text, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime, nullable=False)