"""AC3: merge keeps the furthest status reached by any merged record."""
from __future__ import annotations

from app.models.crm import Lead
from tests.conftest import HEADERS, lead_factory


def _merge(client, master_id, duplicate_ids):
    return client.post(
        "/api/crm/leads/merge",
        json={"master_id": str(master_id), "duplicate_ids": [str(i) for i in duplicate_ids], "confirm": True},
        headers=HEADERS,
    )


def test_contacting_duplicate_promotes_new_master(client, db, aclog):
    master = lead_factory(db, status="new", name="主记录")
    duplicate = lead_factory(db, status="contacting", name="重复记录")
    resp = _merge(client, master.id, [duplicate.id])
    assert resp.status_code == 200, resp.text
    aclog.check("AC3", "merge.status", "contacting", resp.json()["status"])
    db.expire_all()
    aclog.check("AC3", "master.status_in_db", "contacting", db.get(Lead, master.id).status)


def test_qualified_duplicate_promotes_assigned_master(client, db, aclog):
    master = lead_factory(db, status="assigned")
    duplicate = lead_factory(db, status="qualified")
    resp = _merge(client, master.id, [duplicate.id])
    aclog.check("AC3", "qualified_merge.status", "qualified", resp.json()["status"])
    db.expire_all()
    aclog.check("AC3", "qualified_master.status_in_db", "qualified", db.get(Lead, master.id).status)


def test_recycled_duplicate_does_not_downgrade_master(client, db, aclog):
    master = lead_factory(db, status="contacting")
    duplicate = lead_factory(db, status="recycled")
    resp = _merge(client, master.id, [duplicate.id])
    aclog.check("AC3", "no_downgrade.status", "contacting", resp.json()["status"])


def test_status_is_max_of_three_records(client, db, aclog):
    master = lead_factory(db, status="new")
    first = lead_factory(db, status="assigned")
    second = lead_factory(db, status="contacting")
    resp = _merge(client, master.id, [first.id, second.id])
    aclog.check("AC3", "three_records.status", "contacting", resp.json()["status"])
    aclog.check("AC3", "three_records.merged_count", 2, len(resp.json()["merged_ids"]))


def test_converted_master_keeps_converted_status(client, db, aclog):
    master = lead_factory(db, status="converted")
    duplicate = lead_factory(db, status="qualified")
    resp = _merge(client, master.id, [duplicate.id])
    assert resp.status_code == 200, resp.text
    aclog.check("AC3", "converted_master.status", "converted", resp.json()["status"])