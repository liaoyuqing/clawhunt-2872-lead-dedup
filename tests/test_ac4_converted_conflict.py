"""AC4: a converted lead cannot be merged as a duplicate."""
from __future__ import annotations

from app.models.crm import Lead
from tests.conftest import HEADERS, lead_factory


def test_converted_duplicate_returns_409(client, db, aclog):
    master = lead_factory(db, status="new", name="主记录")
    converted = lead_factory(db, status="converted", name="已成交记录")
    resp = client.post(
        "/api/crm/leads/merge",
        json={"master_id": str(master.id), "duplicate_ids": [str(converted.id)], "confirm": True},
        headers=HEADERS,
    )
    assert resp.status_code == 409, resp.text
    aclog.check("AC4", "merge.http_status", 409, resp.status_code)
    aclog.check("AC4", "merge.error_code", "converted_lead_immutable", resp.json()["detail"]["code"])
    aclog.check("AC4", "merge.error_lead_id", str(converted.id), resp.json()["detail"]["lead_id"])
    db.expire_all()
    aclog.check("AC4", "master_untouched.status", "new", db.get(Lead, master.id).status)
    aclog.check("AC4", "converted_untouched.deleted_at", None, db.get(Lead, converted.id).deleted_at)


def test_converted_in_mixed_batch_blocks_whole_merge(client, db, aclog):
    master = lead_factory(db, status="new")
    normal = lead_factory(db, status="contacting")
    converted = lead_factory(db, status="converted")
    resp = client.post(
        "/api/crm/leads/merge",
        json={
            "master_id": str(master.id),
            "duplicate_ids": [str(normal.id), str(converted.id)],
            "confirm": True,
        },
        headers=HEADERS,
    )
    assert resp.status_code == 409, resp.text
    db.expire_all()
    aclog.check("AC4", "batch.rollback_normal.deleted_at", None, db.get(Lead, normal.id).deleted_at)
    aclog.check("AC4", "batch.rollback_master.status", "new", db.get(Lead, master.id).status)


def test_converted_master_can_absorb_live_duplicates(client, db, aclog):
    master = lead_factory(db, status="converted")
    duplicate = lead_factory(db, status="contacting")
    resp = client.post(
        "/api/crm/leads/merge",
        json={"master_id": str(master.id), "duplicate_ids": [str(duplicate.id)], "confirm": True},
        headers=HEADERS,
    )
    assert resp.status_code == 200, resp.text
    aclog.check("AC4", "converted_as_master.http_status", 200, resp.status_code)
    aclog.check("AC4", "converted_as_master.status", "converted", resp.json()["status"])