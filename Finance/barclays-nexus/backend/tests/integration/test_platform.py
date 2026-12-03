"""Audit chain tamper detection, outbox/event bus, WebSocket authorisation, notifications, search, system."""

import uuid

import pytest
from sqlalchemy import select, text

from nexus.core.context import Actor
from nexus.platform.audit import service as audit
from nexus.platform.audit.models import AuditEvent
from nexus.platform.events import service as events
from nexus.platform.iam import service as iam
from nexus.platform.iam.models import User
from nexus.realtime import Connection, Hub
from tests.integration.helpers import approval, new_active_client, new_transaction, ok_move


def test_audit_chain_detects_tampering(db):
    assert audit.verify_chain(db).valid
    target = db.execute(select(AuditEvent).order_by(AuditEvent.id).offset(10).limit(1)).scalar_one()
    # Simulate an attacker with table-owner rights who bypasses the append-only trigger.
    db.execute(text("ALTER TABLE audit.audit_event DISABLE TRIGGER audit_event_append_only"))
    db.execute(text("UPDATE audit.audit_event SET outcome = 'SUCCESS', details = '{}'::jsonb WHERE id = :id"), {"id": target.id})
    db.expire_all()
    result = audit.verify_chain(db)
    db.rollback()  # DDL and DML are transactional: everything is restored
    assert not result.valid and result.first_invalid_id == target.id
    assert audit.verify_chain(db).valid


def test_append_only_trigger_blocks_changes(db):
    with pytest.raises(Exception, match="append-only"):
        db.execute(text("DELETE FROM audit.audit_event WHERE id = (SELECT min(id) FROM audit.audit_event)"))
    db.rollback()
    with pytest.raises(Exception, match="append-only"):
        db.execute(text("UPDATE deal.transaction_event SET summary = 'x' WHERE id = (SELECT min(id) FROM deal.transaction_event)"))
    db.rollback()


def test_outbox_dispatch_delivers_committed_events_once(api, db):
    events.dispatch_pending(db)  # drain anything earlier tests produced
    db.commit()
    received = []
    unsubscribe = events.bus.subscribe(received.append)
    try:
        c = new_active_client(api)
        txn = new_transaction(api, c["id"])
        batch = events.dispatch_pending(db)
        db.commit()
        for e in batch:
            events.bus.deliver(e)
        types = [e.event_type for e in received]
        assert "client.created" in types and "transaction.created" in types
        created = next(e for e in received if e.event_type == "transaction.created")
        assert created.payload["reference"] == txn["reference"]
        assert events.dispatch_pending(db) == []  # already dispatched
    finally:
        unsubscribe()


def _actor(db, username) -> Actor:
    return iam.build_actor(db, db.execute(select(User).where(User.username == username)).scalar_one(), None)


def test_websocket_fanout_respects_data_access(api, db):
    restricted = new_active_client(api, rm="p.sharma", restricted=True)
    txn = new_transaction(api, restricted["id"], owner="p.sharma", desk="RATES-LDN", product_family="RATES",
                          product_type="Interest rate swap")
    event = events.DomainEvent(str(uuid.uuid4()), "transaction.created", "transaction", txn["id"], txn["created_at"], {})
    conns = [Connection(_actor(db, u), token="t") for u in ("p.sharma", "e.walsh", "o.mensah", "r.okafor", "l.fischer")]
    allowed = {c.actor.username for c in Hub._recipients(event, conns)}
    # Owner and compliance see it; the RATES trader and the executive are behind the information barrier.
    assert allowed == {"p.sharma", "e.walsh"}


def test_websocket_requires_valid_session(api, client):
    from starlette.websockets import WebSocketDisconnect

    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/api/v1/ws?token=not-a-token") as ws:
            ws.receive_json()
    with client.websocket_connect(f"/api/v1/ws?token={api.token('r.okafor')}") as ws:
        assert ws.receive_json()["event_type"] == "system.connected"
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect(f"/api/v1/ws?token={api.token('r.okafor')}", headers={"origin": "https://evil.example"}) as ws:
            ws.receive_json()


def test_approvers_are_notified_and_can_mark_read(api):
    txn = new_transaction(api, new_active_client(api)["id"])
    txn = ok_move(api, "j.whitmore", txn, "STRUCTURING")
    txn = ok_move(api, "a.novak", txn, "PRICING")
    txn = ok_move(api, "a.novak", txn, "RISK_REVIEW")
    risk = approval(api, txn, "RISK")
    inbox = api.get("s.reyes", "/api/v1/notifications", params={"unread_only": True}).json()
    mine = [n for n in inbox["items"] if n["resource_ref"] == risk["reference"]]
    assert mine and mine[0]["severity"] == "ACTION" and inbox["unread"] >= 1
    # The requester is not notified of their own request.
    assert not [n for n in api.get("a.novak", "/api/v1/notifications").json()["items"] if n["resource_ref"] == risk["reference"]]
    assert api.post("s.reyes", "/api/v1/notifications/read", {"ids": [mine[0]["id"]]}).json()["updated"] == 1
    # The owner is told when the stage moves.
    owner_inbox = api.get("j.whitmore", "/api/v1/notifications").json()["items"]
    assert any(n["resource_ref"] == txn["reference"] for n in owner_inbox)
    # Actionable queue reflects SoD: the risk officer sees it, the requester does not.
    assert risk["reference"] in {a["reference"] for a in api.get("s.reyes", "/api/v1/approvals", params={"actionable": True}).json()["items"]}
    assert risk["reference"] not in {a["reference"] for a in api.get("a.novak", "/api/v1/approvals", params={"actionable": True}).json()["items"]}


def test_search_and_system_endpoints(api, client):
    hits = api.get("r.okafor", "/api/v1/search", params={"q": "Northmoor"}).json()
    assert hits["client"][0]["title"] == "Northmoor Utilities Group plc"
    assert all(h["kind"] == "transaction" for h in hits["transaction"])
    assert "user" not in hits  # executive cannot search users
    assert api.get("m.ellis", "/api/v1/search", params={"q": "okafor"}).json()["user"][0]["reference"] == "r.okafor"
    info = client.get("/api/v1/system/info").json()
    assert info["data_mode"] == "SYNTHETIC" and info["environment"] == "test"
    assert client.get("/health/ready").json()["status"] == "ready"
    r = client.get("/api/v1/system/info")
    assert r.headers["x-frame-options"] == "DENY" and r.headers["cache-control"] == "no-store"


def test_dashboard_contents_are_honest(api):
    d = api.get("r.okafor", "/api/v1/dashboard/executive").json()
    assert d["data_mode"] == "SYNTHETIC" and d["fx_reference"]["source"] == "SYNTHETIC"
    assert {u["module"] for u in d["unavailable"]} == {"Obligations Manager", "Payments & Settlement", "Pricing Engine", "Risk Analytics"}
    codes = {a["code"] for a in d["alerts"]}
    assert {"KYC_EXPIRED_LIVE", "PAST_MATURITY", "APPROVALS_OVERDUE"} <= codes
    assert "not realised" in d["revenue_note"].lower()
    assert len(d["monthly"]) == 12
