"""Connectors against answers in the form their operators document. No live service is contacted."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import httpx
import pytest

from genii_energy.connectors import CONNECTORS, ConnectorError
from genii_energy.connectors.core import Client, Points, assess, graded, mode_of, public_only
from genii_energy.connectors.registry import entsoe_points, read_csv
from genii_energy.db import tables as t

DAY = "2026-01-10T00:00:00Z"
WINDOW = {"start": "2026-01-10T00:00:00Z", "end": "2026-01-10T02:00:00Z"}
PRICES = """<?xml version="1.0" encoding="UTF-8"?>
<Publication_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-3:publicationdocument:7:3"><TimeSeries><Period>
<timeInterval><start>2026-01-10T00:00Z</start><end>2026-01-10T04:00Z</end></timeInterval><resolution>PT60M</resolution>
<Point><position>1</position><price.amount>71.5</price.amount></Point><Point><position>2</position><price.amount>69.25</price.amount></Point><Point><position>4</position><price.amount>-3.1</price.amount></Point>
</Period></TimeSeries></Publication_MarketDocument>"""
REFUSED = '<Acknowledgement_MarketDocument xmlns="urn:x"><Reason><code>999</code><text>No matching data found</text></Reason></Acknowledgement_MarketDocument>'

ANSWERS = {
    ("carbon_intensity", "intensity"): ({"data": [{"from": "2026-01-10T00:00Z", "to": "2026-01-10T00:30Z", "intensity": {"forecast": 120, "actual": 118, "index": "low"}}, {"from": "2026-01-10T00:30Z", "to": "2026-01-10T01:00Z", "intensity": {"forecast": 125, "actual": None, "index": "low"}}]}, {"gb.carbon_intensity": [118], "gb.carbon_intensity.forecast": [120, 125]}),
    ("carbon_intensity", "mix"): ({"data": [{"from": "2026-01-10T00:00Z", "to": "2026-01-10T00:30Z", "generationmix": [{"fuel": "wind", "perc": 41.2}, {"fuel": "gas", "perc": 20.0}]}]}, {"gb.share.wind": [41.2], "gb.share.gas": [20.0]}),
    ("elexon", "fuel"): ({"data": [{"startTime": DAY, "publishTime": DAY, "settlementPeriod": 1, "fuelType": "CCGT", "generation": 8123}, {"startTime": DAY, "fuelType": "INTFR", "generation": -500}]}, {"gb.generation.ccgt": [8123], "gb.interconnector.intfr": [-500]}),
    ("elexon", "frequency"): ({"data": [{"measurementTime": "2026-01-10T00:00:15Z", "frequency": 50.02}, {"measurementTime": DAY, "frequency": 49.98}]}, {"gb.frequency": [49.98, 50.02]}),
    ("elexon", "demand"): ({"data": [{"startTime": DAY, "settlementPeriod": 1, "initialDemandOutturn": 26100, "initialTransmissionSystemDemandOutturn": 27900}]}, {"gb.demand": [26100]}),
    ("elexon", "market_index"): ({"data": [{"startTime": DAY, "dataProvider": "APXMIDP", "price": 61.3, "volume": 900.5}, {"startTime": "2026-01-10T00:30:00Z", "dataProvider": "N2EXMIDP", "price": 0, "volume": 0}]}, {"gb.price.market_index": [61.3]}),
    ("elexon", "system_price"): ({"data": [{"startTime": DAY, "settlementPeriod": 1, "systemSellPrice": 55.0, "systemBuyPrice": 55.0, "netImbalanceVolume": -120.4}]}, {"gb.price.system": [55.0], "gb.imbalance": [-120.4]}),
    ("neso", "table"): ({"success": True, "result": {"records": [{"DATE": "2026-01-10T00:00:00", "ND": 25000}, {"DATE": "2026-01-10T00:30:00", "ND": "25,400"}]}}, {"neso.0123-4567-89ab.nd": [25000, 25400]}),
    ("ukpn", "table"): ({"total_count": 2, "results": [{"timestamp": "2026-01-10T01:00:00+00:00", "power": 12.5}, {"timestamp": "2026-01-10T00:00:00+00:00", "power": 11.0}]}, {"ukpn.substation-load.power": [11.0, 12.5]}),
    ("open_meteo", "forecast"): ({"hourly": {"time": ["2026-01-10T00:00", "2026-01-10T01:00"], "wind_speed_100m": [9.1, None], "shortwave_radiation": [0, 0], "temperature_2m": [3.5, 3.1]}}, {"weather.54.50,1.50.wind_speed.forecast": [9.1, None], "weather.54.50,1.50.irradiance.forecast": [0, 0], "weather.54.50,1.50.temperature.forecast": [3.5, 3.1]}),
    ("custom", "table"): ("when;gas\n10/01/2026 00:00;71,2\n10/01/2026 01:00;72.5\n".replace("71,2", "71.2").replace(";", ","), {"custom.gas-price": [71.2, 72.5]}),
    ("entsoe", "price"): (PRICES, {"fr.price.day_ahead": [71.5, 69.25, 69.25, -3.1]}),
}  # fmt: skip
EXTRA = {
    ("neso", "table"): {"resource": "0123-4567-89ab", "time": "DATE", "value": "ND"}, ("ukpn", "table"): {"dataset": "substation-load", "time": "timestamp", "value": "power"},
    ("custom", "table"): {"url": "https://prices.example/gas.csv", "time": "when", "value": "gas", "name": "Gas price"},
}  # fmt: skip


def client(key, answer, credential="secret-token-123", **more):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        got = answer(request) if callable(answer) else answer
        if isinstance(got, httpx.Response):
            return got
        return httpx.Response(200, json=got) if isinstance(got, dict) else httpx.Response(200, text=got)

    c = Client(CONNECTORS[key], credential, transport=httpx.MockTransport(handler), **more)
    c.seen = seen
    return c


@pytest.mark.parametrize("key,feed", ANSWERS)
def test_feeds(key, feed):
    answer, expected = ANSWERS[key, feed]
    f = CONNECTORS[key].feed(feed)
    with client(key, answer) as c:
        got = f.fetch(c, f.parameters.model_validate({**WINDOW, **EXTRA.get((key, feed), {})}))
    found = {p.key: [v for _, v in p.values] for p in got.series}
    for name, values in expected.items():
        assert found[name][: len(values)] == values, name
    assert all(at.tzinfo is not None for p in got.series for at, _ in p.values)
    assert all(p.unit and p.quantity for p in got.series)


def test_every_feed_of_a_named_source_has_a_test():
    shared = {"places", "power", "load", "history"}
    for c in CONNECTORS.values():
        for f in c.feeds:
            same = [k for k, x in ANSWERS if CONNECTORS[k].feed(x).fetch is f.fetch]
            assert (c.key, f.key) in ANSWERS or same or f.key in shared, (c.key, f.key)


def test_places():
    row = {"sitename": "Grid substation", "spatial_coordinates": {"lon": -0.1, "lat": 51.5}, "transformers": 3}
    with client("ukpn", {"total_count": 1, "results": [row]}) as c:
        f = c.connector.feed("places")
        got = f.fetch(c, f.parameters(dataset="sites")).places[0].features
    assert got[0]["geometry"]["coordinates"] == [-0.1, 51.5] and got[0]["properties"]["name"] == "Grid substation"
    osm = {"elements": [{"type": "node", "id": 1, "lat": 54.5, "lon": -1.0, "tags": {"power": "substation", "voltage": "132000;33000"}}, {"type": "way", "id": 2, "tags": {"power": "line", "voltage": "400000"}, "geometry": [{"lat": 54.5, "lon": -1}, {"lat": 54.6, "lon": -0.9}]}]}
    with client("osm", osm) as c:
        f = c.connector.feed("power")
        got = f.fetch(c, f.parameters()).places[0].features
    assert [x["geometry"]["type"] for x in got] == ["Point", "LineString"] and got[0]["properties"]["voltage_kv"] == 132


def test_history_of_the_weather_comes_from_the_archive():
    with client("open_meteo", ANSWERS["open_meteo", "forecast"][0]) as c:
        f = c.connector.feed("history")
        f.fetch(c, f.parameters.model_validate(WINDOW))
    assert c.seen[0].url.host == "archive-api.open-meteo.com"


def test_changed_answers_are_refused():
    for body, words in (({"data": [{"from": "2026-01-10T00:00Z"}]}, "intensity"), ({"rows": []}, "data"), ("<html>Maintenance</html>", "expected form")):
        with client("carbon_intensity", body) as c, pytest.raises(ConnectorError, match=words):
            f = c.connector.feed("intensity")
            f.fetch(c, f.parameters.model_validate(WINDOW))


def test_entsoe_documents():
    values = entsoe_points(PRICES, "price.amount")
    assert values[0][0] == datetime(2026, 1, 10, tzinfo=UTC) and len(values) == 4
    with pytest.raises(ConnectorError, match="No matching data"):
        entsoe_points(REFUSED, "price.amount")
    with pytest.raises(ConnectorError, match="declarations"):
        entsoe_points('<!DOCTYPE x [<!ENTITY a "b">]><x/>', "price.amount")


def test_the_key_never_reaches_the_record():
    with client("entsoe", PRICES) as c:
        f = c.connector.feed("price")
        f.fetch(c, f.parameters.model_validate(WINDOW))
        assert "secret-token-123" in str(c.seen[0].url) and "secret-token-123" not in " ".join(c.urls)
    with client("entsoe", PRICES, credential=None) as c, pytest.raises(ConnectorError, match="needs a key"):
        c.request("GET", "api")


def test_nothing_personal_is_sent():
    with client("elexon", ANSWERS["elexon", "frequency"][0]) as c:
        f = c.connector.feed("frequency")
        f.fetch(c, f.parameters.model_validate(WINDOW))
    assert c.seen[0].headers["user-agent"] == "genii-energy"


def test_retries_and_refusals():
    answers = iter([httpx.Response(503), httpx.Response(429), httpx.Response(200, json=ANSWERS["elexon", "frequency"][0])])
    with client("elexon", lambda _: next(answers)) as c:
        c.request("GET", "datasets/FREQ")
        assert len(c.seen) == 3
    for status, words in ((403, "refused"), (404, "status 404"), (500, "status 500")):
        with client("elexon", lambda _, s=status: httpx.Response(s)) as c, pytest.raises(ConnectorError, match=words):
            c.request("GET", "datasets/FREQ")
        assert len(c.seen) == (3 if status == 500 else 1)


@pytest.mark.parametrize("url", ["http://example.org/x", "https://127.0.0.1/x", "https://169.254.169.254/latest/meta-data", "https://[::1]/", "https://10.0.0.8/", "file:///etc/passwd", "https:///x"])
def test_inside_addresses_are_refused(url):
    with pytest.raises(ConnectorError):
        public_only(url)


def test_redirects_are_not_followed():
    with client("custom", lambda _: httpx.Response(302, headers={"location": "https://169.254.169.254/"})) as c, pytest.raises(ConnectorError, match="302"):
        c.request("GET", "https://prices.example/x")
    assert len(c.seen) == 1


def test_quality_and_age():
    now = datetime(2026, 1, 10, 12, tzinfo=UTC)
    step = lambda n: now - timedelta(minutes=30 * n)  # noqa: E731
    p = Points("k", "N", "demand", "MW", [(step(4), 30000.0), (step(3), None), (step(0), 999999.0)], interval_minutes=30, limits=(5000.0, 80000.0))
    q = assess(p, now)
    assert (q["expected"], q["missing"], q["empty"], q["out_of_range"], q["age_minutes"]) == (5, 2, 1, 1, 0) and q["score"] == 20.0
    assert [g for _, _, g in graded(p)] == ["good", "missing", "out_of_range"]
    assert mode_of(p, now) == "live" and mode_of(p, now + timedelta(hours=3)) == "historical"
    p.forecast = True
    assert mode_of(p, now) == "simulation", "a forecast is a calculation"


def test_uploaded_tables():
    assert read_csv("a;b\n10/01/2026 00:30;5\n", "a", "b")[0] == (datetime(2026, 1, 10, 0, 30, tzinfo=UTC), 5.0)
    for text, words in (("", "no rows"), ("a,b\n1,2\n", "no times"), ("a,c\n2026-01-01,2\n", "no column 'b'")):
        with pytest.raises(ConnectorError, match=words):
            read_csv(text, "a", "b")


def test_nothing_is_connected_until_it_answered(app, admin, monkeypatch):
    assert not [c for c in admin.get("/connectors").json() if c["state"] == "connected"]
    assert admin.post("/connectors/elexon/ingest", json={"feed": "frequency"}).status_code == 409, "an administrator switches it on first"
    r = admin.patch("/connectors/entsoe", json={"enabled": True, "credential": "secret-token-123"})
    assert r.json()["has_key"] and "secret-token-123" not in r.text + admin.get("/connectors").text + admin.get("/audit").text
    with app.state.db.session() as s:
        assert "secret-token-123" not in s.query(t.ConnectorConfig).filter_by(key="entsoe").one().credential
    assert admin.patch("/connectors/desnz", json={"enabled": True}).status_code == 409

    now = datetime.now(UTC).replace(microsecond=0)
    body = {"data": [{"measurementTime": (now - timedelta(minutes=m)).isoformat(), "frequency": 50.01} for m in (3, 2, 1)]}
    original = httpx.Client.__init__
    monkeypatch.setattr(httpx.Client, "__init__", lambda self, **k: original(self, **{**k, "transport": httpx.MockTransport(lambda _: httpx.Response(200, json=body))}))
    admin.patch("/connectors/elexon", json={"enabled": True})
    tested = admin.post("/connectors/elexon/test").json()
    assert tested["state"] == "connected" and tested["tested_at"]
    admin.post("/connectors/elexon/ingest", json={"feed": "frequency"})
    record = admin.get("/ingestions").json()[0]
    assert record["state"] == "done" and record["rows"] == 3 and record["source_time"]
    live = admin.get("/control-centre/measured?mode=live").json()
    assert live["series"][0]["value"] == 50.01 and live["series"][0]["source"] == "Elexon Insights" and live["connected"] == ["elexon"]


def test_a_failed_import_says_so(admin, monkeypatch):
    original = httpx.Client.__init__
    monkeypatch.setattr(httpx.Client, "__init__", lambda self, **k: original(self, **{**k, "transport": httpx.MockTransport(lambda _: httpx.Response(404))}))
    admin.patch("/connectors/elexon", json={"enabled": True})
    admin.post("/connectors/elexon/ingest", json={"feed": "frequency"})
    record = admin.get("/ingestions").json()[0]
    assert record["state"] == "failed" and "404" in record["error"]
    assert next(c for c in admin.get("/connectors").json() if c["key"] == "elexon")["state"] == "failed"


def test_handing_results_to_other_genii_products(admin):
    run = admin.post("/runs", json={"study": "carbon.pathway"}).json()["id"]
    for key in ("genii_finance", "genii_enterprise"):
        r = admin.post(f"/connectors/{key}/send", json={"run_id": run})
        assert (r.status_code, r.json()["detail"]["code"]) == (409, "not_configured")
