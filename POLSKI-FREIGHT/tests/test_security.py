"""Who may see and do what: sessions, roles, tenancy, evidence and personal data."""

import json
import time
import uuid
from pathlib import Path

import pyotp
import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from backend.core.config import settings
from backend.core.models import TransportDocument, User
from tests.conftest import API, PASSWORD, PDF, Actor, driver_body, hours, vehicle_body


def sign_in(client, actor, **extra):
    return client.post(f"{API}/auth/login", json={"email": actor.email, "password": PASSWORD} | extra)


def test_everything_needs_a_session(client):
    open_paths = {
        "/auth/register",
        "/auth/login",
        "/auth/refresh",
        "/auth/logout",
        "/public/track/{reference}",
        "/telematics/positions",
        "/finance/provider-webhook",
    }
    for path, methods in client.app.openapi()["paths"].items():
        short = path.removeprefix(API)
        if short in open_paths or not path.startswith(API):
            continue
        url = path
        for name in ("{side}",):
            url = url.replace(name, "shipper")
        while "{" in url:
            url = url[: url.index("{")] + str(uuid.uuid4()) + url[url.index("}") + 1 :]
        for method in methods:
            response = client.request(method.upper(), url, json={})
            assert response.status_code == 401, f"{method} {path} answered {response.status_code} without a session"


def test_login_failures_do_not_reveal_accounts(client, new_company):
    known = new_company("shipper")
    wrong = client.post(f"{API}/auth/login", json={"email": known.email, "password": "wrong-password-123"})
    unknown = client.post(f"{API}/auth/login", json={"email": "nobody@demo.example", "password": "wrong-password-123"})
    assert wrong.status_code == unknown.status_code == 401 and wrong.json() == unknown.json()


def test_repeated_login_attempts_are_limited(client, new_company):
    actor = new_company("shipper")
    codes = [
        client.post(f"{API}/auth/login", json={"email": actor.email, "password": "wrong-password-123"}).status_code
        for _ in range(settings().login_attempts_per_15min + 1)
    ]
    assert codes[-1] == 429 and set(codes[:-1]) == {401}
    assert sign_in(client, actor).status_code == 429  # even the right password has to wait


def test_errors_follow_the_language(client):
    polish = client.get(f"{API}/auth/me").json()
    english = client.get(f"{API}/auth/me", headers={"Accept-Language": "en-GB,en;q=0.9"}).json()
    assert polish["code"] == english["code"] == "not_authenticated"
    assert polish["message"] == "Zaloguj się, aby kontynuować." and english["message"] == "Sign in to continue."


def test_reusing_a_refresh_token_ends_the_session(client, new_company):
    actor = new_company("shipper")
    refresh = lambda token: client.post(f"{API}/auth/refresh", json={"refresh_token": token})
    first = actor.tokens["refresh_token"]
    second = refresh(first).json()["refresh_token"]
    assert refresh(first).status_code == 401  # a copy was used
    assert refresh(second).status_code == 401  # so the thief's and the owner's chain both end


def test_two_factor_codes_work_once(client, new_company, db):
    actor = new_company("shipper")
    secret = actor.post("/auth/mfa/setup")["secret"]
    stored = db.scalar(select(User.mfa_secret).where(User.email == actor.email))
    assert secret.encode() not in bytes(stored)
    totp = pyotp.TOTP(secret)
    actor.post("/auth/mfa/enable", {"code": "000000" if totp.now() != "000000" else "111111"}, 401)
    code = totp.now()
    actor.post("/auth/mfa/enable", {"code": code}, 204)
    assert sign_in(client, actor).json()["code"] == "mfa_required"
    assert sign_in(client, actor, mfa_code=code).json()["code"] == "mfa_invalid"  # already used to enable
    assert sign_in(client, actor, mfa_code=totp.at(time.time() + 30)).status_code == 200


def test_unverified_companies_cannot_trade(new_company, cargo, fleet, login):
    shipper, carrier = new_company("shipper", verified=False), new_company("carrier", verified=False)
    assert shipper.post("/cargo", cargo(), 403)["code"] == "company_not_verified"
    listing = login("zaladowca").get("/cargo", mine=True, status="open")[0]
    assert carrier.post(f"/cargo/{listing['id']}/offers", {"price": 1000}, 403)["code"] == "company_not_verified"
    assert login("nowy").post(f"/cargo/{listing['id']}/offers", {"price": 1000}, 403)["code"] == "company_not_verified"


def test_companies_cannot_reach_each_others_records(new_company, contract, fleet):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    deal = contract(shipper, carrier)
    vehicle, driver = fleet(carrier)
    carrier.post(f"/shipments/{deal['shipment_id']}/assign", {"vehicle_id": vehicle["id"], "driver_id": driver["id"]})
    document = carrier.upload(deal["shipment_id"], "insurance", PDF)
    offer = carrier.get(f"/cargo/{deal['listing_id']}/offers")[0]
    outsider = new_company("forwarder")
    sid = deal["shipment_id"]
    for method, path, body in [
        ("GET", f"/shipments/{sid}", None),
        ("GET", f"/shipments/{sid}/tracking", None),
        ("GET", f"/documents/{document['id']}", None),
        ("GET", f"/offers/{offer['id']}/history", None),
        ("GET", f"/finance/profitability/{sid}", None),
        ("GET", f"/drivers/{driver['id']}/duty", None),
        ("GET", f"/fleet/vehicles/{vehicle['id']}/maintenance", None),
        ("POST", f"/shipments/{sid}/status", {"status": "collected"}),
        ("POST", f"/offers/{offer['id']}/accept", {}),
        ("POST", f"/shipments/{sid}/cancel", {"reason": "not mine to cancel"}),
        ("PUT", f"/drivers/{driver['id']}", driver_body()),
        ("PUT", f"/fleet/vehicles/{vehicle['id']}", vehicle_body()),
        ("POST", "/finance/invoices", {"shipment_id": sid}),
        ("POST", f"/shipments/{sid}/assign", {"vehicle_id": vehicle["id"], "driver_id": driver["id"]}),
        (
            "POST",
            f"/shipments/{sid}/review",
            {"reliability": 1, "punctuality": 1, "communication": 1, "documentation": 1},
        ),
    ]:
        response = outsider.client.request(method, API + path, headers=outsider.headers, json=body)
        assert response.status_code in (403, 404), f"{method} {path}: {response.status_code} {response.text}"
    for listing in (
        "/shipments",
        "/contracts",
        "/offers",
        "/drivers",
        "/fleet/vehicles",
        "/finance/invoices",
        "/disputes",
    ):
        assert outsider.get(listing) == [], listing
    # The shipper is a party to the shipment, but not to the carrier's staff, fleet or costs.
    for path in (f"/drivers/{driver['id']}/duty", f"/fleet/vehicles/{vehicle['id']}/maintenance", "/fleet/vehicles"):
        shipper.get(path, 403)
    shipper.post(f"/shipments/{sid}/assign", {"vehicle_id": vehicle["id"], "driver_id": driver["id"]}, 403)


def test_a_carrier_never_sees_competing_quotes(new_company, cargo):
    shipper, one, two = new_company("shipper", credit=10000), new_company("carrier"), new_company("carrier")
    listing = shipper.post("/cargo", cargo(), 201)
    one.post(f"/cargo/{listing['id']}/offers", {"price": 1100}, 201)
    two.post(f"/cargo/{listing['id']}/offers", {"price": 1050}, 201)
    assert [o["price"] for o in one.get(f"/cargo/{listing['id']}/offers")] == [1100]
    assert len(shipper.get(f"/cargo/{listing['id']}/offers")) == 2


def test_roles_limit_what_colleagues_do(login, admin):
    driver, finance, dispatcher, shipper = (
        login("kierowca"),
        login("ksiegowosc"),
        login("dyspozytor"),
        login("zaladowca"),
    )
    for path in ("/fleet/vehicles", "/finance/invoices", "/cargo", "/drivers", "/companies/me/members"):
        driver.get(path, 403)
    finance.post("/fleet/vehicles", vehicle_body(), 403)
    dispatcher.get("/finance/overview", 403)
    for actor in (driver, finance, dispatcher, shipper):
        actor.get("/admin/revenue", 403)
        actor.call(
            "PUT", f"/companies/{actor.company_id}/credit", 403, json={"credit_limit": 9e6, "payment_terms_days": 30}
        )
        actor.post(
            f"/companies/{actor.company_id}/verification", {"verification": "verified", "evidence": "trust me"}, 403
        )
        if actor is not shipper:
            actor.get("/audit", 403)
    # A manager audits their own company; only the operator sees everybody.
    assert {a["company_id"] for a in shipper.get("/audit", limit=200)} == {shipper.company_id}
    assert len({a["company_id"] for a in admin.get("/audit", limit=200)}) > 1
    # The operator moderates the marketplace, but does not trade on it.
    listing = shipper.get("/cargo", mine=True, status="open")[0]
    admin.post(f"/cargo/{listing['id']}/offers", {"price": 1}, 403)


def test_revoked_member_loses_access_at_once(client, new_company):
    owner = new_company("carrier")
    email = f"{uuid.uuid4().hex[:8]}@demo.example"
    member = owner.post(
        "/companies/me/members",
        {"email": email, "full_name": "Temp", "initial_password": PASSWORD, "role": "dispatcher"},
        201,
    )
    colleague = Actor(client, client.post(f"{API}/auth/login", json={"email": email, "password": PASSWORD}).json())
    owner.call("DELETE", f"/companies/me/members/{member['user_id']}", 204)
    assert client.get(f"{API}/fleet/vehicles", headers=colleague.headers).status_code in (401, 403)
    owner.post(
        "/companies/me/members",
        {"email": f"x{email}", "full_name": "Temp", "initial_password": PASSWORD, "role": "platform_admin"},
        422,
    )


@pytest.mark.parametrize("table", ["audit_logs", "offer_events", "shipment_events", "duty_records"])
def test_history_cannot_be_rewritten(db, table):
    for statement in (f"UPDATE {table} SET created_at = now()", f"DELETE FROM {table}", f"TRUNCATE {table} CASCADE"):
        with pytest.raises(DBAPIError, match="append-only"):
            db.execute(text(statement))
        db.rollback()


def test_documents_are_encrypted_and_checked(new_company, contract, db):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    shipment_id = contract(shipper, carrier)["shipment_id"]
    document = carrier.upload(shipment_id, "insurance", PDF)
    key = db.scalar(select(TransportDocument.storage_key).where(TransportDocument.id == uuid.UUID(document["id"])))
    stored = next(Path(settings().document_dir).rglob(Path(key).name)).read_bytes()
    assert PDF not in stored and b"%PDF" not in stored
    assert shipper.get(f"/documents/{document['id']}") == PDF
    # Content decides the type, not the name the client chose.
    assert (
        carrier.upload(shipment_id, "other", b"MZ\x90\x00 pretending to be a pdf", 415)["code"]
        == "file_type_not_allowed"
    )
    assert carrier.upload(shipment_id, "other", b"<script>alert(1)</script>", 415)["code"] == "file_type_not_allowed"
    assert (
        carrier.upload(shipment_id, "other", b"%PDF-" + b"0" * settings().max_upload_bytes, 413)["code"]
        == "file_too_large"
    )


def test_personal_data_can_be_exported_and_erased(client, new_company, db):
    actor = new_company("shipper")
    assert actor.get("/auth/me/export")["user"]["email"] == actor.email
    actor.post("/auth/me/erase", {"password": "not-the-password"}, 401)
    actor.post("/auth/me/erase", {"password": PASSWORD}, 204)
    assert sign_in(client, actor).status_code == 401
    actor.get("/auth/me", 401)
    assert db.scalar(select(User).where(User.email == actor.email)) is None


def test_location_sharing_is_the_carriers_choice(client, new_company, contract, fleet, db):
    from backend.shipments.tracking import PositionIn, ingest

    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    deal = contract(shipper, carrier)
    vehicle, driver = fleet(carrier)
    sid = deal["shipment_id"]
    carrier.post(f"/shipments/{sid}/assign", {"vehicle_id": vehicle["id"], "driver_id": driver["id"]})
    for status in ("collected", "in_transit"):
        carrier.post(f"/shipments/{sid}/status", {"status": status})
    ingest(
        db,
        [PositionIn(device_ref=vehicle["gps_device_ref"], lat=52.3412, lon=17.0456, recorded_at=hours(0))],
        "telematics",
    )
    db.commit()
    public = lambda: client.get(f"{API}/public/track/{deal['shipment_reference']}").json()["position"]
    for sharing, customer, visitor in (("exact", 52.3412, 52.3), ("approximate", 52.3, 52.3), ("none", None, None)):
        carrier.call("PATCH", "/companies/me", 200, json={"location_sharing": sharing})
        seen = shipper.get(f"/shipments/{sid}/tracking")["position"]
        assert (seen and seen["lat"]) == customer, sharing
        assert (public() and public()["lat"]) == visitor, sharing
    assert carrier.get(f"/shipments/{sid}/tracking")["position"]["lat"] == 52.3412


def test_public_tracking_resists_guessing(client, monkeypatch):
    monkeypatch.setattr(settings(), "public_tracking_per_minute", 5)
    codes = [client.get(f"{API}/public/track/PF-{uuid.uuid4().hex[:8].upper()}").status_code for _ in range(7)]
    assert codes[:5] == [404] * 5 and codes[-1] == 429


def test_injection_in_search_is_data(login):
    shipper = login("zaladowca")
    assert shipper.get("/cargo", q="'; DROP TABLE users; --") == []
    assert shipper.get("/cargo", q="%") is not None
    assert shipper.get("/auth/me")


def test_audit_never_holds_secrets(admin):
    dump = json.dumps(admin.get("/audit", limit=200))
    assert PASSWORD not in dump and "argon2" not in dump
