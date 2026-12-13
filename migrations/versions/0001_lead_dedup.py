"""CRM lead dedup base tables and pg_trgm indexes.

Target: PostgreSQL 16. pg_trgm is required by the 70-point company-name rule;
the database must be created with a UTF-8 libc locale so that CJK strings
produce trigrams (a C locale makes pg_trgm treat every CJK character as a
separator and collapses similarity to 0).
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def _tenant_columns() -> list[sa.Column]:
    return [
        sa.Column("id", sa.Uuid(as_uuid=True), primary_key=True),
        sa.Column("org_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("site_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False),
        sa.Column("created_by", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("updated_at", sa.DateTime(), nullable=False),
        sa.Column("deleted_at", sa.DateTime(), nullable=True),
    ]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pg_trgm")

    op.create_table(
        "crm_company",
        *_tenant_columns(),
        sa.Column("name", sa.String(200), nullable=False),
        sa.Column("core_name", sa.String(200), nullable=True),
        sa.Column("lifecycle_status", sa.String(16), nullable=False, server_default="prospect"),
        sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True),
    )
    op.create_index("ix_crm_company_org_id", "crm_company", ["org_id"])
    op.create_index("ix_crm_company_core_name", "crm_company", ["core_name"])
    op.create_index("ix_crm_company_lifecycle_status", "crm_company", ["lifecycle_status"])

    op.create_table(
        "crm_contact",
        *_tenant_columns(),
        sa.Column("company_id", sa.Uuid(as_uuid=True), sa.ForeignKey("crm_company.id"), nullable=False),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("mobile", sa.String(32), nullable=True),
        sa.Column("mobile_norm", sa.String(32), nullable=True),
    )
    op.create_index("ix_crm_contact_org_id", "crm_contact", ["org_id"])
    op.create_index("ix_crm_contact_company_id", "crm_contact", ["company_id"])
    op.create_index("ix_crm_contact_mobile_norm", "crm_contact", ["mobile_norm"])

    op.create_table(
        "crm_lead",
        *_tenant_columns(),
        sa.Column("name", sa.String(64), nullable=False),
        sa.Column("mobile", sa.String(32), nullable=True),
        sa.Column("mobile_norm", sa.String(32), nullable=True),
        sa.Column("company_name", sa.String(200), nullable=True),
        sa.Column("company_core_name", sa.String(200), nullable=True),
        sa.Column("status", sa.String(16), nullable=False, server_default="new"),
        sa.Column("owner_user_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("owner_assigned_at", sa.DateTime(), nullable=True),
        sa.Column("initial_score", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("demand_summary", sa.Text(), nullable=True),
        sa.Column("source", sa.String(32), nullable=True),
        sa.Column("source_detail", sa.String(500), nullable=True),
        sa.Column("follow_up_due_at", sa.DateTime(), nullable=True),
        sa.Column("merged_into_id", sa.Uuid(as_uuid=True), nullable=True),
    )
    op.create_index("ix_crm_lead_org_id", "crm_lead", ["org_id"])
    op.create_index("ix_crm_lead_created_at", "crm_lead", ["created_at"])
    op.create_index("ix_crm_lead_deleted_at", "crm_lead", ["deleted_at"])
    op.create_index("ix_crm_lead_status", "crm_lead", ["status"])
    op.create_index("ix_crm_lead_mobile_norm", "crm_lead", ["mobile_norm"])
    op.create_index("ix_crm_lead_company_core_name", "crm_lead", ["company_core_name"])
    op.create_index("ix_crm_lead_merged_into_id", "crm_lead", ["merged_into_id"])
    op.execute(
        "CREATE INDEX ix_crm_lead_company_name_trgm ON crm_lead "
        "USING gin (lower(company_name) gin_trgm_ops)"
    )
    op.execute(
        "CREATE INDEX ix_crm_company_name_trgm ON crm_company "
        "USING gin (lower(name) gin_trgm_ops)"
    )

    op.create_table(
        "crm_lead_interaction",
        *_tenant_columns(),
        sa.Column("lead_id", sa.Uuid(as_uuid=True), sa.ForeignKey("crm_lead.id"), nullable=False),
        sa.Column("channel", sa.String(16), nullable=False, server_default="note"),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("occurred_at", sa.DateTime(), nullable=False),
    )
    op.create_index("ix_crm_lead_interaction_org_id", "crm_lead_interaction", ["org_id"])
    op.create_index("ix_crm_lead_interaction_lead_id", "crm_lead_interaction", ["lead_id"])

    op.create_table(
        "crm_change_log",
        *_tenant_columns(),
        sa.Column("entity_type", sa.String(32), nullable=False),
        sa.Column("entity_id", sa.Uuid(as_uuid=True), nullable=False),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.Uuid(as_uuid=True), nullable=True),
        sa.Column("payload", sa.JSON(), nullable=False),
    )
    op.create_index("ix_crm_change_log_org_id", "crm_change_log", ["org_id"])
    op.create_index("ix_crm_change_log_entity_id", "crm_change_log", ["entity_id"])


def downgrade() -> None:
    op.drop_table("crm_change_log")
    op.drop_table("crm_lead_interaction")
    op.drop_index("ix_crm_company_name_trgm", table_name="crm_company")
    op.drop_index("ix_crm_lead_company_name_trgm", table_name="crm_lead")
    op.drop_table("crm_lead")
    op.drop_table("crm_contact")
    op.drop_table("crm_company")