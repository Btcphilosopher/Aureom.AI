"""Pricing, negotiation, matching and the rules around a contract."""

import datetime as dt
from concurrent.futures import ThreadPoolExecutor

import pytest
from sqlalchemy import select

from backend.core.models import CargoListing, FreightContract
from backend.freight.contracts import expire_due
from backend.matching.router import run_automatic
from tests.conftest import hours


@pytest.fixture
def advertise(fleet, place):
    def post(carrier, city="Warsaw", rate=1.4, **changes):
        vehicle, _ = fleet(carrier, changes.pop("vehicle", None))
        body = {
            "vehicle_id": vehicle["id"],
            "current_location_id": place[city],
            "available_from": hours(1),
            "available_until": hours(96),
            "preferred_countries": ["DE"],
            "rate_per_km": rate,
            "currency": "EUR",
        } | changes
        return carrier.post("/capacity", body, 201)

    return post


# ---------------------------------------------------------------- pricing


def test_the_briefs_price_example(login):
    quote = login("zaladowca").post(
        "/pricing/quote",
        {
            "distance_km": 575,
            "price_eur": 1150,
            "operating_cost_eur": 850,
            "weight_kg": 12000,
            "overhead_percent": 8,
            "marketplace_fee_percent": 3,
        },
    )
    r = quote["result"]
    assert (r["price_per_km"], r["cost"]["operating_cost"], r["gross_contribution"]) == (2.0, 850, 300)
    # Contribution is not profit: overheads and the platform fee still come off.
    assert (r["overheads"], r["marketplace_fee"], r["estimated_net_profit"]) == (92, 34.5, 173.5)


def test_a_lane_quote_uses_the_planned_route(login, place):
    actor = login("zaladowca")
    body = {"origin_id": place["Warsaw"], "destination_id": place["Berlin"], "weight_kg": 12000}
    quote = actor.post("/pricing/quote", body)
    assert quote["inputs"]["distance_km"] == 575 and quote["inputs"]["toll_eur"] > 0
    dearer = actor.post("/pricing/quote", body | {"fuel_eur_l": quote["inputs"]["fuel_eur_l"] + 0.5})
    assert dearer["result"]["suggested_price"] > quote["result"]["suggested_price"]
    urgent = actor.post("/pricing/quote", body | {"urgency": "critical"})
    assert urgent["result"]["suggested_price"] > quote["result"]["suggested_price"]
    zloty = actor.post("/pricing/quote", body | {"currency": "PLN"})
    assert zloty["price_in_currency"] > 4 * quote["result"]["price"]


def test_simulator_moves_one_factor_at_a_time(login):
    curves = login("zaladowca").post(
        "/pricing/simulate", {"distance_km": 575, "price_eur": 1150, "operating_cost_eur": 850, "weight_kg": 12000}
    )
    fuel = [p["gross_contribution"] for p in curves["fuel_price"]]
    assert fuel == sorted(fuel, reverse=True) and 300 in fuel
    assert len({p["revenue"] for p in curves["fuel_price"]}) == 1
    sold = [p["gross_contribution"] for p in curves["utilisation"]]
    assert sold == sorted(sold)


@pytest.mark.parametrize(
    ("model", "rate", "total"),
    [("per_km", 2, 1150), ("per_tonne", 100, 1200), ("per_pallet", 50, 1100), ("per_cbm", 20, 1120)],
)
def test_unit_prices_become_job_totals(new_company, cargo, model, rate, total):
    shipper = new_company("shipper")
    listing = shipper.post("/cargo", cargo(price=None, pricing_model=model, unit_rate=rate), 201)
    assert listing["price"] == total and listing["distance_km"] == 575


def test_contract_rate_cards_decide_the_price(new_company, cargo):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    today = dt.date.today()
    listing = shipper.post("/cargo", cargo(price=None, pricing_model="negotiated"), 201)
    carrier.post(f"/cargo/{listing['id']}/offers", {"pricing_model": "contract", "unit_rate": 9}, 422)
    shipper.post(
        "/pricing/rate-cards",
        {
            "carrier_id": carrier.company_id,
            "origin_country": "PL",
            "destination_country": "DE",
            "vehicle_type": "curtainsider",
            "rate_per_km": 1.8,
            "minimum_charge": 400,
            "currency": "EUR",
            "valid_from": str(today),
            "valid_until": str(today + dt.timedelta(days=90)),
        },
        201,
    )
    offer = carrier.post(f"/cargo/{listing['id']}/offers", {"pricing_model": "contract", "unit_rate": 9}, 201)
    assert offer["price"] == 1035  # 575 km × 1.80, whatever rate the caller sent


# ---------------------------------------------------------------- negotiation


def test_negotiation_leaves_a_full_history(new_company, cargo):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    listing = shipper.post("/cargo", cargo(), 201)
    offer = carrier.post(
        f"/cargo/{listing['id']}/offers", {"price": 1300, "conditions": "Pallet exchange excluded"}, 201
    )
    carrier.post(f"/cargo/{listing['id']}/offers", {"price": 1250}, 409)
    path = f"/offers/{offer['id']}"
    assert carrier.post(f"{path}/accept", expect=409)["code"] == "awaiting_other_party"
    shipper.post(f"{path}/counter", {"price": 1180})
    assert shipper.post(f"{path}/accept", expect=409)["code"] == "awaiting_other_party"
    carrier.post(f"{path}/counter", {"price": 1220})
    deal = shipper.post(f"{path}/accept")
    assert (deal["price"], deal["terms"]["conditions"]) == (1220, "Pallet exchange excluded")
    history = carrier.get(f"{path}/history")
    assert [(e["action"], e["price"]) for e in history] == [
        ("submitted", 1300),
        ("countered", 1180),
        ("countered", 1220),
        ("accepted", 1220),
    ]
    shipper.post(f"{path}/counter", {"price": 1}, 409)


def test_withdrawn_quotes_cannot_be_accepted(new_company, cargo):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    listing = shipper.post("/cargo", cargo(), 201)
    offer = carrier.post(f"/cargo/{listing['id']}/offers", {"price": 1100}, 201)
    shipper.post(f"/offers/{offer['id']}/withdraw", expect=403)
    carrier.post(f"/offers/{offer['id']}/withdraw", expect=204)
    assert shipper.post(f"/offers/{offer['id']}/accept", expect=409)["code"] == "offer_not_open"


def test_cargo_is_awarded_once_under_concurrency(new_company, cargo, db):
    shipper = new_company("shipper", credit=100000)
    listing = shipper.post("/cargo", cargo(), 201)
    offers = [new_company("carrier").post(f"/cargo/{listing['id']}/offers", {"price": 1000 + i}, 201) for i in range(6)]
    accept = lambda o: shipper.client.post(f"/api/v1/offers/{o['id']}/accept", headers=shipper.headers).status_code
    with ThreadPoolExecutor(6) as pool:
        codes = sorted(pool.map(accept, offers))
    assert codes == [200, 409, 409, 409, 409, 409]
    assert len(db.scalars(select(FreightContract).where(FreightContract.listing_id == listing["id"])).all()) == 1


def test_credit_limit_holds_under_concurrency(new_company, cargo):
    shipper, carrier = new_company("shipper", credit=2500), new_company("carrier")
    offers = [
        carrier.post(f"/cargo/{shipper.post('/cargo', cargo(price=1000), 201)['id']}/offers", {}, 201) for _ in range(5)
    ]
    accept = lambda o: shipper.client.post(f"/api/v1/offers/{o['id']}/accept", headers=shipper.headers)
    with ThreadPoolExecutor(5) as pool:
        answers = list(pool.map(accept, offers))
    assert sorted(a.status_code for a in answers) == [200, 200, 409, 409, 409]
    assert {a.json()["code"] for a in answers if a.status_code == 409} == {"credit_limit_exceeded"}


def test_instant_booking_only_at_the_advertised_terms(new_company, cargo):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    listing = shipper.post("/cargo", cargo(instant_booking=True), 201)
    assert carrier.post(f"/cargo/{listing['id']}/offers", {"price": 1500}, 201)["status"] == "submitted"
    other = new_company("carrier").post(f"/cargo/{listing['id']}/offers", {}, 201)
    assert other["status"] == "accepted" and other["price"] == 1150
    deal = shipper.get("/contracts")[0]
    assert deal["basis"] == "instant_booking" and deal["carrier_authorised_at"] and deal["shipper_authorised_at"]


def test_expired_insurance_stops_a_contract(new_company, cargo, db):
    from backend.core.models import Carrier

    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    listing = shipper.post("/cargo", cargo(), 201)
    offer = carrier.post(f"/cargo/{listing['id']}/offers", {}, 201)
    db.get(Carrier, carrier.company_id).insurance_valid_until = dt.date.today()
    db.commit()
    assert shipper.post(f"/offers/{offer['id']}/accept", expect=403)["code"] == "carrier_not_eligible"


def test_listing_requirements_are_validated(new_company, cargo, place):
    shipper = new_company("shipper")
    for bad in (
        {"destination_id": place["Warsaw"]},
        {"deliver_by": hours(10)},
        {"collect_at": hours(-5)},
        {"weight_kg": 0},
        {"price": -5},
        {"temp_min_c": 8, "temp_max_c": 2},
        {"currency": "BTC"},
        {"adr_class": "99"},
    ):
        shipper.post("/cargo", cargo(**bad), 422)


def test_expired_listings_close(new_company, cargo, db):
    shipper = new_company("shipper")
    listing = shipper.post("/cargo", cargo(), 201)
    db.get(CargoListing, listing["id"]).collect_at = dt.datetime.now(dt.UTC) - dt.timedelta(minutes=1)
    db.flush()
    assert expire_due(db) == 1
    db.commit()
    assert shipper.get(f"/cargo/{listing['id']}")["status"] == "expired"


# ---------------------------------------------------------------- matching


def test_matches_are_scored_and_explained(new_company, cargo, advertise):
    shipper = new_company("shipper")
    near, far = advertise(new_company("carrier")), advertise(new_company("carrier"), "Gdańsk")
    small = advertise(new_company("carrier"), vehicle={"capacity_kg": 5000})
    cold = advertise(new_company("carrier"), vehicle={"type": "refrigerated", "temp_min_c": -20, "temp_max_c": 20})
    listing = shipper.post("/cargo", cargo(), 201)
    found = shipper.get(f"/matching/cargo/{listing['id']}", limit=50)
    by_id = {m["vehicle"]["id"]: m for m in found["matches"]}
    assert near["id"] in by_id and small["id"] not in by_id and cold["id"] not in by_id
    best = by_id[near["id"]]
    assert 0 <= best["score"] <= 100 and best["empty_km"] < 5 and best["loaded_km"] == 575
    assert abs(sum(c["points"] for c in best["components"]) - best["score"]) < 0.2
    assert best["estimated_margin_eur"] == pytest.approx(best["price_basis_eur"] - best["operating_cost_eur"], abs=0.02)
    if far["id"] in by_id:
        assert by_id[far["id"]]["empty_km"] > 250 and by_id[far["id"]]["score"] < best["score"]
    scores = [m["score"] for m in found["matches"]]
    assert scores == sorted(scores, reverse=True)
    assert found["assumptions"]["live_traffic"] is False


def test_a_match_needs_both_companies(new_company, cargo, advertise):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    listing, vehicle = shipper.post("/cargo", cargo(), 201), advertise(carrier)
    proposal = shipper.post("/matching/proposals", {"listing_id": listing["id"], "availability_id": vehicle["id"]}, 201)
    assert (proposal["shipper_approved"], proposal["carrier_approved"], proposal["status"]) == (True, False, "pending")
    # The shipper approving again changes nothing: the carrier has not agreed.
    assert shipper.post(f"/matching/proposals/{proposal['id']}/approve")["status"] == "pending"
    assert shipper.get("/contracts") == []
    new_company("carrier").post(f"/matching/proposals/{proposal['id']}/approve", expect=404)
    assert carrier.post(f"/matching/proposals/{proposal['id']}/approve")["status"] == "contracted"
    assert shipper.get("/contracts")[0]["basis"] == "match_approval"


def test_automatic_matching_needs_standing_consent_from_both(new_company, cargo, advertise, db):
    shipper, carrier = new_company("shipper", credit=10000), new_company("carrier")
    listing = shipper.post("/cargo", cargo(), 201)
    vehicle = advertise(carrier)
    shipper.put("/matching/rules/shipper", {"mode": "auto_contract", "min_score": 50}, 422)  # needs a price boundary
    shipper.put("/matching/rules/shipper", {"mode": "auto_contract", "min_score": 50, "rate_limit_eur_km": 2.5})
    status = lambda: shipper.get(f"/cargo/{listing['id']}")["status"]
    run_automatic(db)
    db.commit()
    ours = next(p for p in carrier.get("/matching/proposals") if p["availability"]["id"] == vehicle["id"])
    assert (
        status() == "open" and ours["status"] == "pending" and ours["by_standing_rule"] and not ours["carrier_approved"]
    )

    # A second load, now that the carrier has consented at €1.50/km or better.
    carrier.put("/matching/rules/carrier", {"mode": "auto_contract", "min_score": 50, "rate_limit_eur_km": 1.5})
    shipper.post(f"/cargo/{listing['id']}/withdraw", expect=204)
    low = shipper.post("/cargo", cargo(price=600), 201)
    run_automatic(db)
    db.commit()
    assert shipper.get(f"/cargo/{low['id']}")["status"] == "open"  # €1.04/km is below the carrier's limit
    good = shipper.post("/cargo", cargo(price=1150), 201)
    run_automatic(db)
    db.commit()
    assert shipper.get(f"/cargo/{good['id']}")["status"] == "awarded"
    deal = shipper.get("/contracts")[0]
    assert deal["basis"] == "standing_rule" and deal["carrier"]["id"] == carrier.company_id


def test_python_and_rust_agree_on_costs(new_company, cargo, advertise):
    """Quotes are costed in Python and matches in Rust; the same trip must cost the same."""
    shipper = new_company("shipper")
    vehicle = advertise(new_company("carrier"), "Łódź")
    listing = shipper.post("/cargo", cargo(), 201)
    found = shipper.get(f"/matching/cargo/{listing['id']}", limit=50)
    m = next(m for m in found["matches"] if m["vehicle"]["id"] == vehicle["id"])
    cost = shipper.post(
        "/pricing/quote",
        {
            "distance_km": m["loaded_km"],
            "empty_km": m["empty_km"],
            "toll_eur": m["toll_cost_eur"],
            "driving_minutes": m["driving_minutes"],
            "fuel_eur_l": found["assumptions"]["fuel_eur_l"],
            "driver_eur_h": found["assumptions"]["driver_eur_h"],
            "consumption_l_100km": 28,
            "running_eur_km": 0.28,
            "weight_kg": 12000,
        },
    )["result"]["cost"]
    for part in ("fuel", "driver", "vehicle"):
        assert cost[part] == pytest.approx(m[f"{part}_cost_eur"], rel=0.005), part
    assert cost["operating_cost"] == pytest.approx(m["operating_cost_eur"], rel=0.005)
