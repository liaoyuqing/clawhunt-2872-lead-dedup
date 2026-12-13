"""Change-log sink. S2-AUDIT is not delivered yet, so the channel is pluggable:
CRM_AUDIT_CHANNEL=table writes crm_change_log; CRM_AUDIT_CHANNEL=stub is the
empty implementation used until the audit service is wired in."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy.orm import Session

from app.core.clock import utcnow
from app.core.config import get_settings
from app.models.audit import ChangeLog


def record_change(
    session: Session,
    *,
    org_id: uuid.UUID,
    entity_type: str,
    entity_id: uuid.UUID,
    action: str,
    payload: dict[str, Any],
    actor_id: uuid.UUID | None = None,
    now: datetime | None = None,
) -> bool:
    """Return True when a change row was written, False when the stub is active."""
    if get_settings().audit_channel == "stub":
        return False
    session.add(
        ChangeLog(
            org_id=org_id,
            entity_type=entity_type,
            entity_id=entity_id,
            action=action,
            actor_id=actor_id,
            payload=payload,
            created_at=now or utcnow(),
            updated_at=now or utcnow(),
        )
    )
    return True