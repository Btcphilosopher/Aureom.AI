"""The whole business process, from a cargo requirement to a reconciled payment, over HTTP."""

import datetime as dt
import json

from backend.core.config import settings
from tests.conftest import API, PASSWORD, PDF, Actor, hours, sign


def test_manufacturer_to_reconciled_payment(client, admin, new_company, fleet, cargo):
    shipper, carrier = new_company("shipper"), new_company("carrier")
    vehicle, driver = fleet(carrier)

    # The manufacturer publishes; the planning network gives the brief's 575 km.
    listing = shipper.post("/cargo", cargo(), 201)
    assert listing["distance_km"] == 575
    assert listing["reference"] in {c["reference"] for c in carrier.get("/cargo", limit=200)}

    # The carrier quotes, the shipper counters, the carrier accepts the counteroffer.
    offer = carrier.post(f"/cargo/{listing['id']}/offers", {"price": 1300, "vehicle_id": vehicle["id"]}, 201)
    shipper.post(f"/offers/{offer['id']}/counter", {"price": 1500})
    shipper.post(f"/offers/{offer['id']}/accept", expect=409)  # one's own terms cannot be accepted
    contract = carrier.post(f"/offers/{offer['id']}/accept")
    assert (contract["price"], contract["currency"], contract["basis"]) == (1500, "EUR", "award")
    assert contract["order_reference"].startswith("PF-Z-")
    history = shipper.get(f"/offers/{offer['id']}/history")
    assert [(e["action"], e["price"]) for e in history] == [
        ("submitted", 1300),
        ("countered", 1500),
        ("accepted", 1500),
    ]

    # The dispatcher allocates a vehicle and driver.
    shipment_id = contract["shipment_id"]
    assigned = carrier.post(
        f"/shipments/{shipment_id}/assign", {"vehicle_id": vehicle["id"], "driver_id": driver["id"]}
    )
    assert assigned["status"] == "awaiting_collection"

    # The driver, with a login that sees only their own work, reports progress.
    member = carrier.post(
        "/companies/me/members",
        {"email": f"d-{carrier.email}", "full_name": "Test Driver", "initial_password": PASSWORD, "role": "driver"},
        201,
    )
    carrier.put(
        f"/drivers/{driver['id']}",
        {
            "full_name": "Test Driver",
            "licence_no": "TEST-CE",
            "licence_categories": ["CE"],
            "licence_valid_until": driver["licence_valid_until"],
            "user_id": member["user_id"],
        },
    )
    tokens = client.post(f"{API}/auth/login", json={"email": f"d-{carrier.email}", "password": PASSWORD}).json()
    at_wheel = Actor(client, tokens)
    assert [s["id"] for s in at_wheel.get("/shipments")] == [shipment_id]
    assert at_wheel.get(f"/shipments/{shipment_id}")["price"] is None
    at_wheel.post(f"/shipments/{shipment_id}/status", {"status": "delivered"}, 409)  # no skipping
    for status in ("collected", "in_transit"):
        at_wheel.post(f"/shipments/{shipment_id}/status", {"status": status})

    # A signed telematics gateway reports a position near Poznań.
    position = {
        "device_ref": vehicle["gps_device_ref"],
        "lat": 52.35,
        "lon": 17.0,
        "speed_kmh": 80,
        "heading": 270,
        "recorded_at": hours(0),
    }
    body = json.dumps([position]).encode()
    assert (
        client.post(f"{API}/telematics/positions", content=body, headers={"X-Signature": "0" * 64}).status_code == 401
    )
    assert client.post(
        f"{API}/telematics/positions", content=body, headers=sign(settings().telematics_secret, body)
    ).json() == {"stored": 1}
    assert client.post(
        f"{API}/telematics/positions", content=body, headers=sign(settings().telematics_secret, body)
    ).json() == {"stored": 0}
    seen = carrier.get(f"/shipments/{shipment_id}/tracking")
    assert seen["position"]["lat"] == 52.35 and seen["position"]["source"] == "telematics"
    assert 250 < seen["distance_remaining_km"] < 290 and 0.45 < seen["progress"] < 0.6

    # The consignee follows it without an account and learns nothing commercial.
    public = client.get(
        f"{API}/public/track/{contract['shipment_reference']}", headers={"Accept-Language": "en"}
    ).json()
    assert (public["status"], public["origin"], public["destination"]) == ("in_transit", "Warsaw", "Berlin")
    assert public["position"]["precision"] == "approximate" and public["position"]["lat"] == 52.4  # 52.35 rounded
    leaked = json.dumps(public)
    for secret in (
        "1500",
        vehicle["registration"],
        "Test Driver",
        "Furniture",
        shipper.profile["company_name"],
        carrier.profile["company_name"],
    ):
        assert secret not in leaked

    # Delivery waits for the document that proves it, then completes.
    at_wheel.post(f"/shipments/{shipment_id}/status", {"status": "at_destination"})
    assert (
        at_wheel.post(f"/shipments/{shipment_id}/status", {"status": "delivered"})["status"] == "awaiting_documentation"
    )
    document = at_wheel.upload(shipment_id, "pod", PDF)
    assert shipper.get(f"/shipments/{shipment_id}")["status"] == "completed"
    assert shipper.get(f"/documents/{document['id']}") == PDF

    # Finance: invoice, partial payment, bank statement, settled.
    invoice = carrier.post("/finance/invoices", {"shipment_id": shipment_id}, 201)
    assert (invoice["net"], invoice["vat"], invoice["gross"], invoice["tax_code"]) == (1500, 345, 1845, "PL_STANDARD")
    carrier.post("/finance/invoices", {"shipment_id": shipment_id}, 409)
    today = dt.date.today()
    carrier.post(
        "/finance/payments",
        {"invoice_id": invoice["id"], "amount": 845, "received_on": str(today), "external_ref": "BANK-1"},
        201,
    )
    statement = (
        f"date;amount;currency;title;reference\n{today};1 000,00;EUR;Zapłata {invoice['number']};BANK-2\n"
        f"{today};12,00;EUR;nieznana wpłata;BANK-3\n{today};845,00;EUR;{invoice['number']};BANK-1\n"
    )
    result = carrier.call("POST", "/finance/statements", 200, files={"file": ("wyciag.csv", statement.encode())})
    assert result == {"imported": 2, "duplicates": 1, "matched": 1, "unmatched": 1, "errors": []}
    paid = next(i for i in shipper.get("/finance/invoices") if i["id"] == invoice["id"])
    assert (paid["status"], paid["outstanding"]) == ("paid", 0)

    # The platform earned 3 % of €1,500, and both sides may now review each other.
    profit = carrier.get(f"/finance/profitability/{shipment_id}")
    assert profit["costs"] == {"marketplace_fee": 45} and profit["gross_contribution"] == 1455
    review = {"reliability": 5, "punctuality": 5, "communication": 4, "documentation": 5}
    shipper.post(f"/shipments/{shipment_id}/review", review, 201)
    shipper.post(f"/shipments/{shipment_id}/review", review, 409)
    performance = shipper.get(f"/companies/{carrier.company_id}")["performance"]
    assert performance["shipments"] == 1 and performance["reviews"] == 1 and performance["score"] > 75

    # Every commercial step is on the audit trail.
    actions = {a["action"] for a in admin.get("/audit", entity_id=shipment_id)}
    assert {"shipment.assigned", "shipment.status"} <= actions
    assert admin.get("/audit", action="contract.concluded")
    timeline = [e["status"] for e in shipper.get(f"/shipments/{shipment_id}")["events"] if e["kind"] == "status"]
    assert timeline == [
        "new_order",
        "awaiting_quotation",
        "quotation_received",
        "contract_accepted",
        "awaiting_collection",
        "collected",
        "in_transit",
        "at_destination",
        "delivered",
        "awaiting_documentation",
        "completed",
    ]
