"""Running the work: allocation, drivers' hours, fleet, warehouses, customs, disputes and money."""

import datetime as dt
import json
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest

from backend.core.config import settings
from backend.drivers.compliance import assess
from tests.conftest import API, PDF, hours, sign


@pytest.fixture
def deal(new_company, contract):
    shipper, carrier = new_company("shipper", credit=50000), new_company("carrier")
    return SimpleNamespace(shipper=shipper, carrier=carrier, shipment_id=contract(shipper, carrier)["shipment_id"])


def deliver(carrier, shipment_id, pair, document="pod"):
    carrier.post(f"/shipments/{shipment_id}/assign", {"vehicle_id": pair[0]["id"], "driver_id": pair[1]["id"]})
    for status in ("collected", "in_transit", "at_destination", "delivered"):
        carrier.post(f"/shipments/{shipment_id}/status", {"status": status})
    if document:
        carrier.upload(shipment_id, document, PDF)


# ---------------------------------------------------------------- allocation


@pytest.mark.parametrize(
    ("vehicle", "driver", "code", "reason"),
    [
        ({"capacity_kg": 10000}, {}, "vehicle_unsuitable", "capacity"),
        ({"type": "tanker"}, {}, "vehicle_unsuitable", "vehicle_type"),
        ({"insurance_valid_until": str(dt.date.today())}, {}, "vehicle_unsuitable", "insurance_expired"),
        ({"inspection_valid_until": str(dt.date.today())}, {}, "vehicle_unsuitable", "inspection_expired"),
        ({"status": "maintenance"}, {}, "vehicle_unsuitable", "status"),
        ({}, {"licence_categories": ["B"]}, "driver_unsuitable", "licence_category"),
        ({}, {"licence_valid_until": str(dt.date.today())}, "driver_unsuitable", "licence_expired"),
    ],
)
def test_unfit_vehicles_and_drivers_are_refused(deal, fleet, vehicle, driver, code, reason):
    v, d = fleet(deal.carrier, vehicle, driver)
    answer = deal.carrier.post(
        f"/shipments/{deal.shipment_id}/assign", {"vehicle_id": v["id"], "driver_id": d["id"]}, 409
    )
    assert answer["code"] == code and reason in answer["detail"]


def test_dangerous_goods_need_trained_people(new_company, contract, fleet):
    shipper, carrier = new_company("shipper", credit=50000), new_company("carrier")
    sid = contract(shipper, carrier, adr_class="3")["shipment_id"]
    v, d = fleet(carrier)
    path, body = f"/shipments/{sid}/assign", {"vehicle_id": v["id"], "driver_id": d["id"]}
    assert "adr" in carrier.post(path, body, 409)["detail"]
    v, d = fleet(carrier, {"equipment": ["gps", "adr"]})
    body = {"vehicle_id": v["id"], "driver_id": d["id"]}
    assert carrier.post(path, body, 409)["code"] == "driver_unsuitable"
    carrier.post(f"/drivers/{d['id']}/documents", {"kind": "adr", "valid_until": d["licence_valid_until"]}, 201)
    assert carrier.post(path, body)["status"] == "awaiting_collection"


def test_one_vehicle_cannot_serve_two_overlapping_orders(new_company, contract, fleet):
    shipper, carrier = new_company("shipper", credit=50000), new_company("carrier")
    v, d = fleet(carrier)
    ids = [contract(shipper, carrier)["shipment_id"] for _ in range(2)]
    call = lambda sid: (
        carrier.client.post(
            f"{API}/shipments/{sid}/assign", headers=carrier.headers, json={"vehicle_id": v["id"], "driver_id": d["id"]}
        ).status_code
    )
    with ThreadPoolExecutor(2) as pool:
        assert sorted(pool.map(call, ids)) == [200, 409]


# ---------------------------------------------------------------- driving and rest times

MONDAY = dt.datetime(2026, 3, 2, 6, tzinfo=ZoneInfo("Europe/Warsaw"))


def day(offset, *parts):
    """parts: ('driving', 4.5), ('rest', 0.75) … from 06:00 on the given day."""
    at, out = MONDAY + dt.timedelta(days=offset), []
    for kind, length in parts:
        out.append(SimpleNamespace(kind=kind, starts_at=at, ends_at=at + dt.timedelta(hours=length)))
        at += dt.timedelta(hours=length)
    return out


def codes(records, at):
    return [(f.code, f.severity) for f in assess(records, at).findings]


NINE = [("driving", 4.5), ("rest", 0.75), ("driving", 4.5)]
TEN = [("driving", 4.5), ("rest", 0.75), ("driving", 4.5), ("rest", 0.75), ("driving", 1)]


def test_a_legal_day_has_no_findings():
    state = assess(day(0, *NINE), MONDAY + dt.timedelta(hours=9.75))
    assert (
        state.findings == []
        and state.driving_today_h == 9
        and state.remaining_today_h == 0
        and state.driving_week_h == 9
    )


def test_a_split_break_counts_only_in_the_legal_order():
    split = lambda a, b: day(0, ("driving", 2), ("rest", a), ("driving", 2.5), ("rest", b), ("driving", 2))
    later = MONDAY + dt.timedelta(hours=8)
    assert codes(split(0.25, 0.5), later) == []
    assert codes(split(0.5, 0.25), later) == [("break_missed", "infringement")]


def test_driving_limits():
    evening = MONDAY + dt.timedelta(hours=15)
    assert codes(day(0, ("driving", 5)), evening) == [("break_missed", "infringement")]
    assert codes(day(0, *TEN), evening) == [("daily_driving_extended", "warning")]
    assert ("daily_driving_exceeded", "infringement") in codes(day(0, *TEN, ("rest", 0.75), ("driving", 0.5)), evening)
    # The ten-hour day is allowed twice a week.
    week = [r for n in range(3) for r in day(n, *TEN)]
    assert codes(week, MONDAY + dt.timedelta(days=2, hours=15))[-1] == ("daily_driving_extended", "infringement")


def test_weekly_and_fortnightly_limits():
    # Records may overstate a day; the weekly total has to be caught on its own.
    week = [r for n in range(6) for r in day(n, *TEN)]
    assert "weekly_driving_exceeded" in dict(codes(week, MONDAY + dt.timedelta(days=5, hours=20)))
    fortnight = [r for n in (0, 1, 2, 3, 4, 7, 8, 9, 10, 11) for r in day(n, *TEN)]
    state = assess(fortnight, MONDAY + dt.timedelta(days=11, hours=20))
    assert "fortnightly_driving_exceeded" in [f.code for f in state.findings] and state.remaining_week_h == 0


def test_weekly_rest_is_required_after_six_days():
    days = [r for n in range(7) for r in day(n, ("driving", 4))]
    assert codes(days, MONDAY + dt.timedelta(days=6, hours=5)) == [("weekly_rest_overdue", "infringement")]


def test_duty_records_are_corrected_in_the_open(new_company, fleet, db):
    from backend.core.models import DutyRecord

    carrier = new_company("carrier")
    _, driver = fleet(carrier)
    path = f"/drivers/{driver['id']}/duty"
    first = carrier.post(path, {"kind": "driving", "starts_at": hours(-10), "ends_at": hours(-7)}, 201)
    carrier.post(path, {"kind": "rest", "starts_at": hours(-8), "ends_at": hours(-6)}, 409)  # overlaps
    carrier.post(path, {"kind": "driving", "starts_at": hours(-2), "ends_at": hours(3)}, 422)  # not driven yet
    fix = {"kind": "driving", "starts_at": hours(-10), "ends_at": hours(-6), "supersedes_id": first["id"]}
    carrier.post(path, fix, 422)  # no reason given
    carrier.post(path, fix | {"reason": "end time was mistyped"}, 201)
    records = carrier.get(path)
    assert first["id"] in {r["id"] for r in records} and len(records) == 2
    assert carrier.get("/drivers")[0]["compliance"]["driving_today_h"] == 4
    # A tachograph record cannot be touched from here at all.
    tachograph = DutyRecord(
        driver_id=driver["id"],
        kind="driving",
        starts_at=dt.datetime.now(dt.UTC) - dt.timedelta(hours=30),
        ends_at=dt.datetime.now(dt.UTC) - dt.timedelta(hours=26),
        source="tachograph",
    )
    db.add(tachograph)
    db.commit()
    carrier.post(
        path,
        {
            "kind": "rest",
            "starts_at": hours(-30),
            "ends_at": hours(-26),
            "supersedes_id": str(tachograph.id),
            "reason": "make it look like rest",
        },
        403,
    )


# ---------------------------------------------------------------- fleet and routes


def test_maintenance_costs_reach_the_books(new_company, fleet):
    carrier = new_company("carrier")
    vehicle, _ = fleet(carrier)
    today = str(dt.date.today())
    record = carrier.post(f"/fleet/vehicles/{vehicle['id']}/maintenance", {"kind": "Tyres", "scheduled_on": today}, 201)
    assert "maintenance_due" in carrier.get("/fleet/vehicles")[0]["alerts"]
    done = {"completed_on": today, "cost": 1200, "mileage_km": 150000}
    carrier.post(f"/fleet/maintenance/{record['id']}/complete", done)
    carrier.post(f"/fleet/maintenance/{record['id']}/complete", done, 409)
    assert carrier.get("/finance/expenses")[0]["amount"] == 1200
    assert carrier.get("/fleet/vehicles")[0]["mileage_km"] == 150000


def test_utilisation_reflects_real_trips(deal, fleet):
    pair = fleet(deal.carrier)
    deliver(deal.carrier, deal.shipment_id, pair)
    row = deal.carrier.get("/fleet/utilisation", days=30)["vehicles"][0]
    assert (row["trips"], row["loaded_km"], row["revenue"]) == (1, 575, 1150)
    assert row["estimated_running_costs"] > 0 and row["gross_contribution"] == pytest.approx(
        1150 - row["estimated_running_costs"], abs=0.02
    )


def test_route_options_are_compared_honestly(login, place):
    plan = login("dyspozytor").post("/routes/plan", {"location_ids": [place["Gdańsk"], place["Prague"]]})
    options = {o["objective"]: o for o in plan["options"]}
    assert options["shortest"]["km"] <= min(o["km"] for o in options.values())
    assert options["fastest"]["total_minutes"] <= min(o["total_minutes"] for o in options.values())
    assert options["cheapest"]["operating_cost_eur"] <= min(o["operating_cost_eur"] for o in options.values())
    assert plan["notes"]["live_traffic"] is False
    there = login("dyspozytor").post(
        "/routes/plan", {"location_ids": [place["Warsaw"], place["Berlin"]], "round_trip": True}
    )
    assert there["options"][0]["km"] == pytest.approx(1150, rel=0.05)


def test_multi_drop_tours_respect_capacity_and_order(login, place):
    body = {
        "start_id": place["Warsaw"],
        "round_trip": True,
        "capacity_kg": 24000,
        "stops": [
            {"location_id": place["Łódź"], "action": "collect", "weight_kg": 14000},
            {"location_id": place["Poznań"], "action": "deliver", "weight_kg": 14000, "collected_at_stop": 0},
            {"location_id": place["Wrocław"], "action": "collect", "weight_kg": 14000},
            {"location_id": place["Katowice"], "action": "deliver", "weight_kg": 14000, "collected_at_stop": 2},
        ],
    }
    order = [v["stop"] for v in login("dyspozytor").post("/routes/optimise", body)["visits"]]
    assert sorted(order) == [0, 1, 2, 3] and order.index(0) < order.index(1) and order.index(2) < order.index(3)
    # Both loads never fit at once, so one is delivered before the other is collected.
    assert order.index(1) < order.index(2) or order.index(3) < order.index(0)


# ---------------------------------------------------------------- warehouses


def test_docks_and_floor_space_are_not_oversold(new_company, place):
    keeper = new_company("warehouse")
    site = keeper.post(
        "/warehouses", {"location_id": place["Łódź"], "name": "Test", "pallet_capacity": 100, "docks": 2}, 201
    )
    book = {"direction": "inbound", "starts_at": hours(5), "ends_at": hours(6), "pallets": 20}
    call = lambda _: keeper.client.post(f"{API}/warehouses/{site['id']}/bookings", headers=keeper.headers, json=book)
    with ThreadPoolExecutor(4) as pool:
        answers = list(pool.map(call, range(4)))
    assert sorted(a.status_code for a in answers) == [201, 201, 409, 409]
    assert {a.json()["dock"] for a in answers if a.status_code == 201} == {1, 2}
    keeper.post(f"/warehouses/{site['id']}/bookings", book | {"starts_at": hours(6.01), "ends_at": hours(7)}, 201)

    goods = {"description": "Paper rolls", "pallets": 30, "weight_kg": 9000}
    call = lambda _: keeper.client.post(f"{API}/warehouses/{site['id']}/stock", headers=keeper.headers, json=goods)
    with ThreadPoolExecutor(5) as pool:
        answers = list(pool.map(call, range(5)))
    assert sorted(a.status_code for a in answers) == [201, 201, 201, 409, 409]
    units = [a.json()["id"] for a in answers if a.status_code == 201]
    group = keeper.post(f"/warehouses/{site['id']}/consolidate", {"unit_ids": units[:2]})
    assert (group["pallets"], group["weight_kg"]) == (60, 18000)
    keeper.post(f"/warehouses/{site['id']}/dispatch", {"unit_ids": units[:2]})
    keeper.post(f"/warehouses/{site['id']}/dispatch", {"unit_ids": units[:1]}, 409)
    mine = keeper.get("/warehouses", mine=True)[0]
    assert (mine["pallets_stored"], mine["pallets_free"]) == (30, 70)


# ---------------------------------------------------------------- customs and simulated integrations


def test_simulated_integrations_say_so(new_company, contract, place):
    shipper, carrier = new_company("shipper", credit=50000), new_company("carrier")
    sid = contract(shipper, carrier, destination_id=place["London"], deliver_by=hours(120))["shipment_id"]
    detail = shipper.get(f"/shipments/{sid}")
    assert detail["customs_required"] is True
    record = shipper.post(f"/shipments/{sid}/customs", {"procedure": "export"}, 201)
    assert record["status"] == "draft"
    shipper.post(f"/customs/{record['id']}/submit", expect=409)
    record = shipper.post(
        f"/shipments/{sid}/customs",
        {"procedure": "export", "broker_name": "Agencja Celna", "hs_code": "940360", "goods_value": 20000},
        201,
    )
    receipt = shipper.post(f"/customs/{record['id']}/submit")
    assert receipt["simulated"] and receipt["reference"].startswith("SIM-") and "SYMULACJA" in receipt["message_pl"]
    row = next(c for c in shipper.get(f"/shipments/{sid}")["customs"] if c["id"] == record["id"])
    assert row["mrn"] is None and row["status"] == "submitted_simulated"
    ecmr = carrier.post(f"/shipments/{sid}/documents/ecmr")
    assert ecmr["simulated"] and "no electronic consignment note" in ecmr["message_en"]
    draft = carrier.post(f"/shipments/{sid}/documents/cmr", expect=201)
    assert draft["generated_draft"] and carrier.get(f"/documents/{draft['id']}").startswith(b"%PDF")


def test_a_generated_draft_does_not_prove_delivery(deal, fleet):
    deliver(deal.carrier, deal.shipment_id, fleet(deal.carrier), document=None)
    deal.carrier.post(f"/shipments/{deal.shipment_id}/documents/cmr", expect=201)
    assert deal.shipper.get(f"/shipments/{deal.shipment_id}")["status"] == "awaiting_documentation"


# ---------------------------------------------------------------- reviews and disputes


def test_only_parties_to_a_finished_job_may_review(deal, fleet, new_company):
    stars = {"reliability": 5, "punctuality": 5, "communication": 5, "documentation": 5}
    path = f"/shipments/{deal.shipment_id}/review"
    assert deal.shipper.post(path, stars, 403)["code"] == "review_not_allowed"
    new_company("shipper").post(path, stars, 404)
    deliver(deal.carrier, deal.shipment_id, fleet(deal.carrier))
    deal.shipper.post(path, stars, 201)
    deal.carrier.post(path, stars | {"payment": 4}, 201)
    assert len(deal.shipper.get(f"/companies/{deal.carrier.company_id}/reviews")) == 1


def test_disputes_pause_the_shipment_until_resolved(deal, fleet, admin):
    pair = fleet(deal.carrier)
    deal.carrier.post(
        f"/shipments/{deal.shipment_id}/assign", {"vehicle_id": pair[0]["id"], "driver_id": pair[1]["id"]}
    )
    deal.carrier.post(f"/shipments/{deal.shipment_id}/status", {"status": "collected"})
    case = deal.shipper.post(
        f"/shipments/{deal.shipment_id}/disputes",
        {"category": "damage", "description": "Two pallets were crushed.", "claimed_amount": 400},
        201,
    )
    deal.carrier.post(f"/shipments/{deal.shipment_id}/status", {"status": "in_transit"}, 409)
    photo = deal.shipper.upload(deal.shipment_id, "evidence", b"\x89PNG\r\n\x1a\n" + b"0" * 64)
    deal.shipper.post(f"/disputes/{case['id']}/evidence", {"document_id": photo["id"], "note": "at the ramp"}, 204)
    verdict = {"resolution": "Carrier credits the damaged pallets.", "outcome": "resume"}
    deal.shipper.post(f"/disputes/{case['id']}/resolve", verdict, 403)
    assert admin.post(f"/disputes/{case['id']}/resolve", verdict)["status"] == "resolved"
    assert deal.carrier.get(f"/shipments/{deal.shipment_id}")["status"] == "collected"


def test_cancelling_reverses_the_commission(deal, admin):
    fees = lambda: admin.get("/admin/revenue", days=2)["accrued"]
    before = fees()
    deal.shipper.post(f"/shipments/{deal.shipment_id}/cancel", {"reason": "Goods are not ready"})
    assert before - fees() == pytest.approx(34.5)  # 3 % of €1,150


# ---------------------------------------------------------------- finance


def test_the_briefs_finance_example(new_company, contract, fleet):
    """€1,800 from the customer, €1,250 to the carrier, €250 fuel and €50 other costs leave €250."""
    client, forwarder, carrier = new_company("shipper"), new_company("forwarder", credit=50000), new_company("carrier")
    sid = contract(forwarder, carrier, price=1250)["shipment_id"]
    deliver(carrier, sid, fleet(carrier))
    forwarder.post(
        "/finance/invoices",
        {
            "shipment_id": sid,
            "recipient_id": client.company_id,
            "currency": "EUR",
            "lines": [{"description": "Transport", "net": 1800}],
        },
        201,
    )
    today = str(dt.date.today())
    for category, amount in (("fuel", 250), ("administration", 50)):
        forwarder.post(
            "/finance/expenses",
            {"category": category, "amount": amount, "currency": "EUR", "incurred_on": today, "shipment_id": sid},
            201,
        )
    result = forwarder.get(f"/finance/profitability/{sid}")
    assert (
        result["revenue"],
        result["costs"]["carrier_payment"],
        result["costs_total"],
        result["gross_contribution"],
    ) == (1800, 1250, 1550, 250)
    assert "not net profit" in result["note"]
    # The carrier learns nothing about the forwarder's margin.
    assert "1800" not in json.dumps(carrier.get(f"/finance/profitability/{sid}"))


def test_invoice_numbers_have_no_gaps(new_company):
    seller, buyer = new_company("forwarder"), new_company("shipper")
    body = {"recipient_id": buyer.company_id, "lines": [{"description": "Storage", "net": 100}]}
    call = lambda _: seller.client.post(f"{API}/finance/invoices", headers=seller.headers, json=body).json()["number"]
    with ThreadPoolExecutor(6) as pool:
        numbers = sorted(pool.map(call, range(8)))
    assert [int(n.rsplit("/", 1)[1]) for n in numbers] == list(range(1, 9))


def test_vat_follows_the_rules_table(new_company, client, admin):
    seller, polish = new_company("forwarder"), new_company("shipper")
    other = client.post(
        f"{API}/auth/register",
        json={
            "email": f"de-{seller.email}",
            "password": "correct-horse-battery",
            "full_name": "Test",
            "company_name": "Test GmbH",
            "company_kind": "shipper",
            "country": "DE",
            "city": "Berlin",
            "vat_id": f"DE{seller.company_id[:8]}",
        },
    ).json()
    from tests.conftest import Actor

    german = Actor(client, other)
    bill = lambda who, **x: seller.post(
        "/finance/invoices",
        {"recipient_id": who.company_id, "currency": "EUR", "lines": [{"description": "Transport", "net": 1000}]} | x,
        201,
    )
    assert (bill(polish)["vat"], bill(polish)["tax_code"]) == (230, "PL_STANDARD")
    assert (bill(german)["vat"], bill(german)["tax_code"]) == (0, "EU_REVERSE_CHARGE")
    today = str(dt.date.today())
    report = seller.get("/finance/vat", since=today, until=today)
    assert {(r["tax_code"], r["net"], r["vat"]) for r in report} == {
        ("PL_STANDARD", 2000, 460),
        ("EU_REVERSE_CHARGE", 2000, 0),
    }


def test_carrier_can_only_bill_the_agreed_price(deal, fleet):
    deal.carrier.post("/finance/invoices", {"shipment_id": deal.shipment_id}, 409)  # not delivered yet
    deliver(deal.carrier, deal.shipment_id, fleet(deal.carrier))
    invoice = deal.carrier.post(
        "/finance/invoices", {"shipment_id": deal.shipment_id, "lines": [{"description": "Extra", "net": 9999}]}, 201
    )
    assert invoice["net"] == 1150


def test_provider_webhook_is_signed_and_idempotent(client, new_company):
    seller, buyer = new_company("forwarder"), new_company("shipper")
    invoice = seller.post(
        "/finance/invoices",
        {"recipient_id": buyer.company_id, "currency": "EUR", "lines": [{"description": "Transport", "net": 100}]},
        201,
    )
    body = json.dumps(
        {
            "invoice_id": invoice["id"],
            "amount": 123,
            "currency": "EUR",
            "transaction_id": f"T-{invoice['id']}",
            "received_on": str(dt.date.today()),
        }
    ).encode()
    url = f"{API}/finance/provider-webhook"
    assert client.post(url, content=body, headers={"X-Signature": "f" * 64}).status_code == 401
    signed = sign(settings().payment_webhook_secret, body)
    assert client.post(url, content=body, headers=signed).json() == {"result": "matched"}
    assert client.post(url, content=body, headers=signed).json() == {"result": "duplicate"}
    assert next(i for i in seller.get("/finance/invoices"))["status"] == "paid"
    seller.post(
        "/finance/payments",
        {"invoice_id": invoice["id"], "amount": 1, "received_on": str(dt.date.today()), "external_ref": "X-1"},
        409,
    )


def test_commission_is_three_percent_unless_configured(new_company, contract, admin):
    shipper, carrier = new_company("shipper", credit=50000), new_company("carrier")
    fee = lambda sid: carrier.get(f"/finance/profitability/{sid}")["costs"]["marketplace_fee"]
    assert fee(contract(shipper, carrier, price=1500)["shipment_id"]) == 45
    rule = admin.put("/admin/fee-rules", {"stream": "booking_commission", "category": "international", "percent": 2})
    try:
        assert fee(contract(shipper, carrier, price=1500)["shipment_id"]) == 30
    finally:
        admin.call("DELETE", f"/admin/fee-rules/{rule['id']}", 204)
