"""Merge retention rules: owner, score, demand summary, source detail, follow-up and interactions."""
from __future__ import annotations

import uuid
from datetime import timedelta

from sqlalchemy import select

from app.models.audit import ChangeLog
from app.models.crm import Lead, LeadInteraction
from tests.conftest import ACTOR, AGENT_A, AGENT_B, HEADERS, NOW, OTHER_ORG, ORG, lead_factory


def add_interaction(db, lead, content: str = "通话记录") -> LeadInteraction:
    row = LeadInteraction(
        org_id=lead.org_id,
        site_id=uuid.uuid4(),
        lead_id=lead.id,
        channel="call",
        content=content,
        occurred_at=NOW - timedelta(days=1),
        created_at=NOW - timedelta(days=1),
        updated_at=NOW - timedelta(days=1),
    )
    db.add(row)
    db.commit()
    return row


def merge_call(client, master, duplicates, **overrides):
    body = {
        "master_id": str(master.id),
        "duplicate_ids": [str(item.id) for item in duplicates],
        "confirm": True,
    }
    body.update(overrides)
    return client.post("/api/crm/leads/merge", json=body, headers=HEADERS)


def test_merge_keeps_every_retention_rule(client, db):
    master = lead_factory(
        db, status="new", initial_score=10, demand="主需求", source="manual",
        source_detail="老备注", days_ago=3, follow_up_in_days=5, name="主线索",
    )
    first = lead_factory(
        db, status="contacting", owner=AGENT_A, assigned_days_ago=10, initial_score=40,
        demand="需求一", source="intake", days_ago=6, follow_up_in_days=2, name="重复一",
    )
    second = lead_factory(
        db, status="lost", owner=AGENT_B, assigned_days_ago=5, initial_score=25,
        demand="需求二", source="web", days_ago=1, follow_up_in_days=1, name="重复二",
    )
    add_interaction(db, first, "重复一通话")
    add_interaction(db, first, "重复一回访")
    moved_rows = [add_interaction(db, second, "重复二通话")]

    response = merge_call(client, master, [first, second])
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "contacting"
    assert body["owner_user_id"] == str(AGENT_A)
    assert body["initial_score"] == 40
    assert body["demand_summary"] == "需求一；主需求；需求二"
    assert body["source_detail"] == "老备注；合并来源：intake、web"
    assert body["follow_up_due_at"] == (NOW + timedelta(days=2)).isoformat()
    assert body["interactions_moved"] == 3
    assert body["change_logged"] is True

    db.expire_all()
    stored_master = db.get(Lead, master.id)
    stored_first = db.get(Lead, first.id)
    stored_second = db.get(Lead, second.id)
    assert stored_master.status == "contacting"
    assert stored_master.owner_user_id == AGENT_A
    assert stored_master.merged_into_id is None
    assert stored_first.deleted_at is not None and stored_first.merged_into_id == master.id
    assert stored_second.deleted_at is not None and stored_second.merged_into_id == master.id
    moved = db.scalars(select(LeadInteraction).where(LeadInteraction.lead_id == master.id)).all()
    assert len(moved) == 3
    assert moved_rows[0].id in {row.id for row in moved}
    log = db.scalar(select(ChangeLog).where(ChangeLog.entity_id == master.id, ChangeLog.action == "merge"))
    assert log is not None and log.actor_id == ACTOR


def test_master_owner_wins_over_duplicates(client, db):
    master = lead_factory(db, owner=AGENT_B, assigned_days_ago=20, status="assigned")
    dup = lead_factory(db, owner=AGENT_A, assigned_days_ago=30, status="new")
    response = merge_call(client, master, [dup])
    assert response.status_code == 200, response.text
    assert response.json()["owner_user_id"] == str(AGENT_B)
    assert response.json()["status"] == "assigned"


def test_master_without_owner_takes_earliest_assignment(client, db):
    master = lead_factory(db, status="new")
    later = lead_factory(db, owner=AGENT_B, assigned_days_ago=2, status="new")
    earlier = lead_factory(db, owner=AGENT_A, assigned_days_ago=9, status="new")
    response = merge_call(client, master, [later, earlier])
    assert response.status_code == 200, response.text
    assert response.json()["owner_user_id"] == str(AGENT_A)


def test_qualified_duplicate_promotes_master(client, db):
    master = lead_factory(db, status="assigned")
    dup = lead_factory(db, status="qualified")
    response = merge_call(client, master, [dup])
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "qualified"


def test_follow_up_ignores_closed_leads(client, db):
    master = lead_factory(db, status="new", follow_up_in_days=4)
    open_dup = lead_factory(db, status="contacting", follow_up_in_days=3)
    lost_dup = lead_factory(db, status="lost", follow_up_in_days=1)
    response = merge_call(client, master, [open_dup, lost_dup])
    assert response.status_code == 200, response.text
    assert response.json()["follow_up_due_at"] == (NOW + timedelta(days=3)).isoformat()


def test_merge_twice_reports_missing_duplicate(client, db):
    master = lead_factory(db)
    dup = lead_factory(db)
    assert merge_call(client, master, [dup]).status_code == 200
    again = merge_call(client, master, [dup])
    assert again.status_code == 404
    assert again.json()["detail"]["code"] == "lead_not_found"