"""Analytics, the assistant, languages, realtime delivery, background jobs and speed."""

import datetime as dt
import re
import time
import uuid

import pytest
from sqlalchemy import select, text

from backend.core import events
from backend.core.config import settings
from backend.core.engines import match
from backend.core.errors import MESSAGES
from backend.core.models import GPSPosition, Notification, ShipmentStatus
from backend.shipments.tracking import purge_expired
from services.notification_engine import templates, worker
from services.notification_engine.simulator import advance_vehicles
from tests.conftest import ROOT

# ---------------------------------------------------------------- dashboard and map


@pytest.mark.parametrize("who", ["zaladowca", "przewoznik", "spedytor", "magazyn", "ksiegowosc", "dyspozytor", "admin"])
def test_every_workspace_has_its_figures(login, who):
    board = login(who).get("/dashboard")
    assert board["contains_synthetic_data"] is True and board["active_carriers"] > 0
    assert board["gross_margin"] == pytest.approx(board["freight_revenue"] - board["transport_expenditure"], abs=0.02)


def test_map_filters(login):
    admin = login("admin")
    everything = admin.get("/map")
    kinds = {m["kind"] for m in everything["markers"]}
    assert {
        "vehicle_available",
        "vehicle_in_transit",
        "warehouse",
        "port",
        "rail_terminal",
        "distribution_centre",
    } <= kinds, kinds
    assert everything["lines"] and all(
        m["simulated"] for m in everything["markers"] if m["kind"] == "vehicle_in_transit"
    )
    german = admin.get("/map", country="DE")["markers"]
    # A moving vehicle has no country of its own; it is shown when its lane touches the chosen one.
    assert german and {m["country"] for m in german if m["kind"] != "vehicle_in_transit"} == {"DE"}
    cold = admin.get("/map", vehicle_type="refrigerated")["markers"]
    assert {m["vehicle_type"] for m in cold if m["kind"].startswith("vehicle")} == {"refrigerated"}


# ---------------------------------------------------------------- models


def test_price_model_beats_its_baseline_and_says_how_well(login, place):
    actor = login("przewoznik")
    estimate = actor.get("/analytics/price", origin_id=place["Warsaw"], destination_id=place["Berlin"])
    quality = estimate["quality"]
    assert quality["mean_absolute_error"] < quality["baseline_error"] and quality["tested_on"] > 50
    assert estimate["low_eur"] < estimate["price_eur"] < estimate["high_eur"] and 0.8 < estimate["rate_eur_km"] < 3.5
    assert any("synthetic" in s.lower() for s in quality["sources"])


def test_forecast_has_a_measured_error(login):
    result = login("przewoznik").get("/analytics/forecast", weeks=6)
    assert len(result["forecast"]) == 6 and result["quality"]["mean_absolute_error"] >= 0 and result["assumptions"]


# ---------------------------------------------------------------- assistant

QUESTIONS = [
    (
        "find_trucks",
        "Znajdź dostępne ciężarówki w pobliżu Warszawy jadące w kierunku Niemiec",
        "Find available trucks near Warsaw travelling towards Germany.",
    ),
    (
        "top_routes",
        "Które trasy mają największy popyt w tym tygodniu?",
        "Which routes have the highest freight demand this week?",
    ),
    (
        "profitability",
        "Oblicz opłacalność transportu 20 ton z Gdańska do Pragi",
        "Calculate the profitability of a 20-tonne shipment from Gdańsk to Prague.",
    ),
    (
        "best_carriers",
        "Którzy przewoźnicy mają najlepsze wyniki dostaw?",
        "Which carriers have the best delivery performance?",
    ),
    (
        "return_cargo",
        "Gdzie pojazdy potrzebują ładunków powrotnych?",
        "Where are vehicles currently travelling without return cargo?",
    ),
    (
        "capacity_shortage",
        "Które regiony Polski mają największy niedobór pojazdów?",
        "Which Polish regions have the greatest capacity shortage?",
    ),
]


@pytest.mark.parametrize(("intent", "polish", "english"), QUESTIONS)
def test_assistant_answers_the_same_in_both_languages(login, client, intent, polish, english):
    actor = login("spedytor")
    ask = lambda q, lang: client.post(
        "/api/v1/analytics/assistant", json={"question": q}, headers=actor.headers | {"Accept-Language": lang}
    ).json()
    pl, en = ask(polish, "pl"), ask(english, "en")
    assert (pl["intent"], en["intent"]) == (intent, intent)
    assert pl["rows"] and len(pl["rows"]) == len(en["rows"]) and pl["text"] != en["text"]
    assert pl["assumptions"] and en["assumptions"] and pl["sources"]


def test_assistant_understands_the_lane(login):
    answer = login("spedytor").post(
        "/analytics/assistant", {"question": "Oblicz opłacalność transportu 20 ton z Gdańska do Pragi"}
    )
    assert answer["text"].startswith("Gdańsk → Praga, 20\u00a0000 kg")
    figures = dict(answer["rows"])
    assert figures["gross_contribution"] == pytest.approx(figures["price"] - figures["operating_cost"], abs=0.02)


def test_assistant_cannot_act(login):
    actor = login("spedytor")
    before = len(actor.get("/contracts", limit=200)), len(actor.get("/offers", limit=200))
    for order in (
        "Accept the best offer and sign the contract",
        "Zapłać wszystkie faktury",
        "Book the cheapest truck to Berlin now",
    ):
        actor.post("/analytics/assistant", {"question": order})
    assert (len(actor.get("/contracts", limit=200)), len(actor.get("/offers", limit=200))) == before


# ---------------------------------------------------------------- languages


def test_messages_exist_in_both_languages():
    for code, (polish, english) in MESSAGES.items():
        assert polish and english and polish != english, code
    for code, versions in templates.TEMPLATES.items():
        fields = [set(re.findall(r"{(\w+)}", " ".join(v))) for v in versions]
        assert fields[0] == fields[1], code
    assert set(templates.STATUSES) == {s.value for s in ShipmentStatus} - {"new_order"}
    assert templates.render("shipment_status", {"shipment": "PF-1", "status": "delivered"}, "pl")[1].endswith(
        "dostarczono."
    )


def test_every_notification_the_platform_sends_has_a_text():
    used = set()
    for path in (ROOT / "backend").rglob("*.py"):
        used |= set(re.findall(r'notify\(\s*db,\s*[^"]*?"([a-z_]+)"', path.read_text(encoding="utf-8")))
    assert used and used <= set(templates.TEMPLATES), used - set(templates.TEMPLATES)


# ---------------------------------------------------------------- realtime and background work


def test_websocket_delivers_company_events_only(client, new_company, cargo):
    shipper, carrier, outsider = new_company("shipper"), new_company("carrier"), new_company("carrier")
    listing = shipper.post("/cargo", cargo(), 201)
    with client.websocket_connect("/ws") as feed, client.websocket_connect("/ws") as other:
        feed.send_text(shipper.tokens["access_token"])
        other.send_text(outsider.tokens["access_token"])
        assert feed.receive_json() == other.receive_json() == {"type": "ready"}
        carrier.post(f"/cargo/{listing['id']}/offers", {"price": 1100}, 201)
        seen = [feed.receive_json() for _ in range(2)]
        assert {"offer", "shipment_status"} == {m["type"] for m in seen}
        events.client.publish(events.channel(outsider.company_id), '{"type":"probe"}')
        assert other.receive_json() == {"type": "probe"}  # nothing about the offer came first


def test_websocket_refuses_a_bad_token(client):
    from starlette.websockets import WebSocketDisconnect

    with client.websocket_connect("/ws") as feed:
        feed.send_text("not-a-token")
        with pytest.raises(WebSocketDisconnect) as closed:
            feed.receive_text()
    assert closed.value.code == 4401


def test_nothing_is_announced_before_commit(db, monkeypatch):
    sent = []
    monkeypatch.setattr(events.client, "publish", lambda _, body: sent.append(body))
    company = {uuid.uuid4()}
    events.publish(db, company, {"n": 1})
    with pytest.raises(RuntimeError), db.begin_nested():
        db.execute(text("select 1"))
        events.publish(db, company, {"n": 2})
        raise RuntimeError
    with db.begin_nested():
        db.execute(text("select 1"))
        events.publish(db, company, {"n": 3})
    assert sent == []
    db.commit()
    assert sent == ['{"n": 1}', '{"n": 3}']


def test_worker_jobs(db, login):
    login("zaladowca")
    while worker.deliver(db):  # what other tests left behind; one run sends a hundred at most
        db.commit()
    for name, _, job in [*worker.JOBS, *worker.JOBS]:  # twice: the later jobs write notifications too
        worker.run_job(name, job)
    assert db.scalar(select(Notification.id).where(Notification.sent_at.is_(None)).limit(1)) is None


def test_simulated_movement_is_labelled(db):
    db.execute(
        text(
            "UPDATE vehicles SET last_seen_at = now() - interval '20 minutes' WHERE gps_device_ref LIKE 'SIM-%' AND last_seen_at IS NOT NULL"
        )
    )
    moved = advance_vehicles(db)
    db.commit()
    assert moved > 0
    newest = db.scalars(select(GPSPosition).order_by(GPSPosition.recorded_at.desc()).limit(moved)).all()
    assert {p.source for p in newest} == {"simulated"}


def test_old_positions_are_deleted(db, login):
    carrier = login("przewoznik")
    vehicle = carrier.get("/fleet/vehicles")[0]["id"]
    for age in (500, 1):
        db.add(
            GPSPosition(
                vehicle_id=vehicle,
                point="SRID=4326;POINT(20 52)",
                source="telematics",
                recorded_at=dt.datetime.now(dt.UTC) - dt.timedelta(days=age),
            )
        )
    db.commit()
    assert purge_expired(db) >= 1
    db.commit()
    oldest = db.scalar(
        select(GPSPosition.recorded_at)
        .where(GPSPosition.vehicle_id == vehicle)
        .order_by(GPSPosition.recorded_at)
        .limit(1)
    )
    assert oldest > dt.datetime.now(dt.UTC) - dt.timedelta(days=carrier.get("/companies/me")["gps_retention_days"])


# ---------------------------------------------------------------- service health and speed


def test_health_metrics_and_headers(client):
    assert client.get("/health").json()["status"] == "ok"
    page = client.get("/track")
    assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]
    client.get("/api/v1/auth/me")
    assert 'route="/auth/me"' in client.get("/metrics").text


def test_missing_engine_is_reported_not_replaced(login, place, monkeypatch):
    monkeypatch.setattr(settings(), "route_engine_url", "http://127.0.0.1:9")
    answer = login("dyspozytor").post("/routes/plan", {"location_ids": [place["Warsaw"], place["Berlin"]]}, 503)
    assert answer["code"] == "engine_unavailable"


def test_matching_two_thousand_vehicles_is_fast():
    now = time.time() / 60
    cargo = {
        "id": "c",
        "origin": {"lat": 52.23, "lon": 21.01},
        "destination": {"lat": 52.52, "lon": 13.4},
        "destination_country": "DE",
        "collect_at": now + 1440,
        "deliver_by": now + 4000,
        "weight_kg": 12000,
        "volume_m3": 56,
        "pallets": 22,
        "vehicle_types": ["curtainsider"],
        "equipment": [],
        "temp_min_c": None,
        "temp_max_c": None,
        "adr": False,
        "price_eur": 1150,
    }
    fleet = [
        {
            "id": str(i),
            "vehicle_type": "curtainsider",
            "at": {"lat": 50.5 + i % 40 / 10, "lon": 16 + i % 77 / 10},
            "heading_for": None,
            "preferred_countries": ["DE"],
            "available_from": now,
            "available_until": now + 9000,
            "weight_kg": 24000,
            "volume_m3": 90,
            "pallet_places": 33,
            "equipment": [],
            "temp_min_c": None,
            "temp_max_c": None,
            "consumption_l_100km": 28,
            "running_cost_eur_km": 0.28,
            "rate_eur_km": 1.4,
            "minimum_charge_eur": 0,
            "reliability": 80,
            "road": {"gross_weight_t": 40, "height_m": 4, "euro_class": 6},
        }
        for i in range(2000)
    ]
    match({"cargo": [cargo], "vehicles": fleet[:10], "limit": 1, "settings": {"fuel_eur_l": 1.4, "max_empty_km": 400}})
    started = time.perf_counter()
    result = match(
        {"cargo": [cargo], "vehicles": fleet, "limit": 10, "settings": {"fuel_eur_l": 1.4, "max_empty_km": 400}}
    )[0]
    elapsed = time.perf_counter() - started
    assert result["considered"] == 2000 and len(result["matches"]) == 10
    assert elapsed < 1.0, f"{elapsed:.2f}s"


def test_common_pages_answer_quickly(login):
    actor = login("spedytor")
    for path in ("/dashboard", "/map", "/cargo", "/capacity", "/shipments", "/offers"):
        actor.get(path)
        started = time.perf_counter()
        actor.get(path)
        assert time.perf_counter() - started < 1.5, path
