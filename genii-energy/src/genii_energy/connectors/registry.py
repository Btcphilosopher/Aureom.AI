"""The sources GENII Energy knows, with the feeds it can read.

The formats follow each operator's public documentation. A connector counts as working only after its test has succeeded
from the installation that uses it.
"""

from __future__ import annotations

import csv
import io
import itertools
import json
import re
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
from pydantic import Field

from genii_energy.connectors.core import (
    Client,
    Connector,
    ConnectorError,
    Feed,
    Fetched,
    Loose,
    Places,
    Points,
    Window,
    aware,
)

Z = "%Y-%m-%dT%H:%MZ"

# --- Carbon Intensity (NESO) ---


class _CiValue(Loose):
    forecast: float | None = None
    actual: float | None = None


class _CiRow(Loose):
    start: datetime = Field(alias="from")
    intensity: _CiValue


class _CiReply(Loose):
    data: list[_CiRow]


class _MixPart(Loose):
    fuel: str
    perc: float


class _MixRow(Loose):
    start: datetime = Field(alias="from")
    generationmix: list[_MixPart]


class _MixReply(Loose):
    data: list[_MixRow]


def _intensity(c: Client, p: Window) -> Fetched:
    start, end = p.period(24, 24)
    rows = c.json(f"intensity/{start:{Z}}/{end:{Z}}", _CiReply).data
    actual = [(aware(r.start), r.intensity.actual) for r in rows if r.intensity.actual is not None]
    planned = [(aware(r.start), r.intensity.forecast) for r in rows]
    common = {"quantity": "carbon_intensity", "unit": "g/kWh", "region": "GB", "interval_minutes": 30, "limits": (0.0, 1000.0)}
    return Fetched([Points("gb.carbon_intensity", "Carbon intensity, Great Britain", values=actual, **common), Points("gb.carbon_intensity.forecast", "Carbon intensity forecast, Great Britain", values=planned, forecast=True, **common)])  # type: ignore[arg-type]


def _mix(c: Client, p: Window) -> Fetched:
    start, end = p.period(24)
    out: dict[str, list[tuple[datetime, float | None]]] = {}
    for r in c.json(f"generation/{start:{Z}}/{end:{Z}}", _MixReply).data:
        for part in r.generationmix:
            out.setdefault(part.fuel, []).append((aware(r.start), part.perc))  # type: ignore[arg-type]
    return Fetched([Points(f"gb.share.{f}", f"Share of {f} in generation, Great Britain", "generation_share", "%", v, "GB", 30, limits=(0.0, 100.0)) for f, v in out.items()])


# --- Elexon Insights ---


class _Fuel(Loose):
    startTime: datetime
    fuelType: str
    generation: float


class _FuelReply(Loose):
    data: list[_Fuel]


class _Frequency(Loose):
    measurementTime: datetime
    frequency: float


class _FrequencyReply(Loose):
    data: list[_Frequency]


class _Index(Loose):
    startTime: datetime
    dataProvider: str
    price: float
    volume: float


class _IndexReply(Loose):
    data: list[_Index]


class _System(Loose):
    startTime: datetime
    systemSellPrice: float | None = None
    netImbalanceVolume: float | None = None


class _SystemReply(Loose):
    data: list[_System]


class _Demand(Loose):
    startTime: datetime
    initialDemandOutturn: float | None = None


class _DemandReply(Loose):
    data: list[_Demand]


FUELS = {"CCGT": "Gas, combined cycle", "OCGT": "Gas, open cycle", "NUCLEAR": "Nuclear", "WIND": "Wind", "PS": "Pumped storage", "NPSHYD": "Hydro", "BIOMASS": "Biomass", "COAL": "Coal", "OIL": "Oil", "OTHER": "Other"}
CABLES = {"INTFR": "IFA (France)", "INTIFA2": "IFA2 (France)", "INTELEC": "ElecLink (France)", "INTNED": "BritNed (Netherlands)", "INTNEM": "Nemo Link (Belgium)", "INTNSL": "North Sea Link (Norway)", "INTVKL": "Viking Link (Denmark)", "INTIRL": "Moyle (Northern Ireland)", "INTEW": "East-West (Ireland)", "INTGRNL": "Greenlink (Ireland)"}


def _fuel(c: Client, p: Window) -> Fetched:
    start, end = p.period(6)
    out: dict[str, list[tuple[datetime, float | None]]] = {}
    for r in c.json("datasets/FUELINST", _FuelReply, {"publishDateTimeFrom": f"{start:{Z}}", "publishDateTimeTo": f"{end:{Z}}", "format": "json"}).data:
        out.setdefault(r.fuelType, []).append((aware(r.startTime), r.generation))  # type: ignore[arg-type]
    series = []
    for f, v in out.items():
        cable = f in CABLES or f.startswith("INT")
        series.append(Points(f"gb.{'interconnector' if cable else 'generation'}.{f.lower()}", CABLES.get(f) or FUELS.get(f, f), "interconnector_flow" if cable else "generation", "MW", sorted(set(v)), "GB", 5, limits=(-5000.0, 40000.0)))
    return Fetched(series)


def _frequency(c: Client, p: Window) -> Fetched:
    start, end = p.period(1)
    rows = c.json("datasets/FREQ", _FrequencyReply, {"measurementDateTimeFrom": f"{start:{Z}}", "measurementDateTimeTo": f"{end:{Z}}", "format": "json"}).data
    return Fetched([Points("gb.frequency", "System frequency, Great Britain", "frequency", "Hz", sorted((aware(r.measurementTime), r.frequency) for r in rows), "GB", limits=(47.0, 52.0))])  # type: ignore[misc]


def _index(c: Client, p: Window) -> Fetched:
    start, end = p.period(48)
    rows = [r for r in c.json("balancing/pricing/market-index", _IndexReply, {"from": f"{start:{Z}}", "to": f"{end:{Z}}", "dataProviders": "APXMIDP", "format": "json"}).data if r.volume > 0]
    market = {"market": "Market index", "region": "GB", "currency": "GBP", "delivery_period": "half hour", "product": "Short-term market index"}
    return Fetched([Points("gb.price.market_index", "Market index price, Great Britain", "price", "GBP/MWh", sorted((aware(r.startTime), r.price) for r in rows), "GB", 30, market=market, limits=(-500.0, 6000.0))])  # type: ignore[misc]


def _system_price(c: Client, p: Window) -> Fetched:
    start, end = p.period(24)
    rows: list[_System] = []
    day = start.date()
    while day <= end.date():
        rows += c.json(f"balancing/settlement/system-prices/{day}", _SystemReply, {"format": "json"}).data
        day += timedelta(days=1)
    market = {"market": "Balancing mechanism", "region": "GB", "currency": "GBP", "delivery_period": "half hour", "product": "System price"}
    times = [(aware(r.startTime), r) for r in rows]
    price = [(t, r.systemSellPrice) for t, r in times if start <= t < end]  # type: ignore[operator]
    volume = [(t, r.netImbalanceVolume) for t, r in times if start <= t < end]  # type: ignore[operator]
    return Fetched([
        Points("gb.price.system", "System price, Great Britain", "price", "GBP/MWh", price, "GB", 30, market=market, limits=(-1000.0, 9999.0)),  # type: ignore[arg-type]
        Points("gb.imbalance", "Net imbalance volume, Great Britain", "imbalance", "MWh", volume, "GB", 30),  # type: ignore[arg-type]
    ])  # fmt: skip


def _demand(c: Client, p: Window) -> Fetched:
    start, end = p.period(48)
    rows = c.json("demand/outturn", _DemandReply, {"settlementDateFrom": f"{start:%Y-%m-%d}", "settlementDateTo": f"{end:%Y-%m-%d}", "format": "json"}).data
    values = sorted((aware(r.startTime), r.initialDemandOutturn) for r in rows if r.initialDemandOutturn is not None)
    return Fetched([Points("gb.demand", "National demand, Great Britain", "demand", "MW", values, "GB", 30, limits=(5000.0, 80000.0))])  # type: ignore[arg-type]


# --- CKAN portals ---


class CkanTable(Window):
    resource: str = Field(title="Resource identifier", pattern=r"^[0-9a-fA-F-]{8,64}$")
    time: str = Field(title="Column with the time")
    value: str = Field(title="Column with the value")
    quantity: str = Field("demand", title="Quantity")
    unit: str = Field("MW", title="Unit")
    name: str = Field("", title="Name of the series")
    limit: int = Field(5000, title="Rows", ge=1, le=32000)


class _CkanInfo(Loose):
    records: list[dict[str, Any]]


class _CkanReply(Loose):
    success: bool
    result: _CkanInfo


def when(text: Any) -> datetime | None:
    s = str(text).strip()
    for form in (None, "%d/%m/%Y %H:%M", "%d/%m/%Y %H:%M:%S", "%d-%m-%Y %H:%M", "%d/%m/%Y", "%d-%b-%Y", "%d-%b-%y"):
        try:
            return aware(datetime.fromisoformat(s.replace("Z", "+00:00")) if form is None else datetime.strptime(s, form))
        except ValueError:
            continue
    return None


def number(x: Any) -> float | None:
    try:
        return float(str(x).replace(",", "").strip())
    except ValueError:
        return None


def _table_points(rows: list[dict[str, Any]], p: Any, connector: str) -> Points:
    if rows and (p.time not in rows[0] or p.value not in rows[0]):
        raise ConnectorError(f"The table has no column '{p.time if p.time not in rows[0] else p.value}'. It has: {', '.join(list(rows[0])[:20])}")
    values = [(t, number(r[p.value])) for r in rows if (t := when(r[p.time]))]
    if rows and not values:
        raise ConnectorError(f"The column '{p.time}' holds no times that can be read")
    lo, hi = aware(p.start), aware(p.end)
    values = sorted(((t, v) for t, v in values if (not lo or t >= lo) and (not hi or t < hi)), key=lambda x: x[0])
    steps = [round((b[0] - a[0]).total_seconds() / 60) for a, b in itertools.pairwise(values)]
    interval = max(set(steps), key=steps.count) if steps else None
    return Points(f"{connector}.{p.resource if hasattr(p, 'resource') else p.dataset}.{p.value}".lower()[:150], p.name or p.value, p.quantity, p.unit, values, interval_minutes=interval or None)


def _ckan(c: Client, p: CkanTable) -> Fetched:
    reply = c.json("api/3/action/datastore_search", _CkanReply, {"resource_id": p.resource, "limit": p.limit})
    return Fetched([_table_points(reply.result.records, p, c.connector.key)])


def _ckan_test(c: Client) -> str:
    class Found(Loose):
        success: bool
        result: dict[str, Any]

    found = c.json("api/3/action/package_search", Found, {"rows": 1})
    return f"The catalogue lists {found.result.get('count', 0)} datasets"


CKAN_FEED = Feed("table", "A table of the data portal", "Depends on the dataset", CkanTable, _ckan)

# --- Opendatasoft portals ---


class OdsTable(Window):
    dataset: str = Field(title="Dataset identifier", pattern=r"^[\w@.-]{2,120}$")
    time: str = Field(title="Column with the time")
    value: str = Field(title="Column with the value")
    quantity: str = Field("demand", title="Quantity")
    unit: str = Field("MW", title="Unit")
    name: str = Field("", title="Name of the series")


class OdsPlaces(Window):
    dataset: str = Field(title="Dataset identifier", pattern=r"^[\w@.-]{2,120}$")
    position: str = Field("spatial_coordinates", title="Column with the position")
    label: str = Field("sitename", title="Column with the name")
    limit: int = Field(500, title="Rows", ge=1, le=5000)


class _OdsReply(Loose):
    total_count: int
    results: list[dict[str, Any]]


def _ods_rows(c: Client, dataset: str, limit: int, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    while len(rows) < limit:
        reply = c.json(f"api/explore/v2.1/catalog/datasets/{dataset}/records", _OdsReply, {"limit": min(100, limit - len(rows)), "offset": len(rows), **(params or {})})
        rows += reply.results
        if not reply.results or len(rows) >= reply.total_count:
            break
    return rows


def _ods(c: Client, p: OdsTable) -> Fetched:
    return Fetched([_table_points(_ods_rows(c, p.dataset, 5000, {"order_by": f"{p.time} desc"}), p, c.connector.key)])


def _ods_places(c: Client, p: OdsPlaces) -> Fetched:
    out = []
    for r in _ods_rows(c, p.dataset, p.limit):
        at = r.get(p.position)
        if isinstance(at, dict) and "lon" in at and "lat" in at:
            out.append(feature(float(at["lon"]), float(at["lat"]), str(r.get(p.label) or "Site"), {k: v for k, v in r.items() if isinstance(v, str | int | float) and k != p.position}))
    if not out:
        raise ConnectorError(f"No row has a position in the column '{p.position}'")
    return Fetched(places=[Places(p.dataset, out)])


def _ods_test(c: Client) -> str:
    found = c.json("api/explore/v2.1/catalog/datasets", _OdsReply, {"limit": 1})
    return f"The catalogue lists {found.total_count} datasets"


ODS_FEEDS = (Feed("table", "A table of the data portal", "Depends on the dataset", OdsTable, _ods), Feed("places", "Sites with a position", "Depends on the dataset", OdsPlaces, _ods_places))


def _ods_key(r: httpx.Request, key: str) -> None:
    r.headers["Authorization"] = f"Apikey {key}"


def feature(lon: float, lat: float, name: str, properties: dict[str, Any]) -> dict[str, Any]:
    return {"type": "Feature", "geometry": {"type": "Point", "coordinates": [lon, lat]}, "properties": {**properties, "name": name}}


# --- ENTSO-E ---

ZONES = {"GB": "10YGB----------A", "FR": "10YFR-RTE------C", "BE": "10YBE----------2", "NL": "10YNL----------L", "DE-LU": "10Y1001A1001A82H", "NO2": "10YNO-2--------T", "IE-SEM": "10Y1001A1001A59C", "DK1": "10YDK-1--------W"}


class EntsoeWindow(Window):
    zone: str = Field("FR", title="Bidding zone", json_schema_extra={"enum": list(ZONES)})


def _strip(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def entsoe_points(document: str, field_: str) -> list[tuple[datetime, float | None]]:
    """Read an ENTSO-E document. A position that is left out repeats the value before it."""
    if "<!DOCTYPE" in document or "<!ENTITY" in document:
        raise ConnectorError("The document contains declarations that are not accepted")
    try:
        root = ET.fromstring(document)
    except ET.ParseError:
        raise ConnectorError("ENTSO-E did not send an XML document") from None
    if "Acknowledgement" in _strip(root.tag):
        reason = next((e.text for e in root.iter() if _strip(e.tag) == "text"), "No matching data")
        raise ConnectorError(f"ENTSO-E: {reason}")
    out: dict[datetime, float | None] = {}
    for period in (e for e in root.iter() if _strip(e.tag) == "Period"):
        start = end = None
        step, points = timedelta(hours=1), {}
        for e in period:
            name = _strip(e.tag)
            if name == "timeInterval":
                for x in e:
                    if _strip(x.tag) == "start":
                        start = when(x.text)
                    else:
                        end = when(x.text)
            elif name == "resolution":
                m = re.fullmatch(r"PT(\d+)([MH])", (e.text or "").strip())
                if m:
                    step = timedelta(minutes=int(m[1])) if m[2] == "M" else timedelta(hours=int(m[1]))
            elif name == "Point":
                values = {_strip(x.tag): x.text for x in e}
                points[int(values["position"] or 0)] = number(values.get(field_))
        if start is None or end is None:
            raise ConnectorError("An ENTSO-E period has no start or end")
        value = None
        for i in range(1, round((end - start) / step) + 1):
            value = points.get(i, value)
            out[start + (i - 1) * step] = value
    return sorted(out.items())


def _entsoe(kind: str) -> Any:
    def fetch(c: Client, p: EntsoeWindow) -> Fetched:
        if p.zone not in ZONES:
            raise ConnectorError(f"Unknown bidding zone '{p.zone}'")
        start, end = p.period(48, 24 if kind == "price" else 0)
        zone, period = ZONES[p.zone], {"periodStart": f"{start:%Y%m%d%H00}", "periodEnd": f"{end:%Y%m%d%H00}"}
        if kind == "price":
            values = entsoe_points(c.text("api", {"documentType": "A44", "in_Domain": zone, "out_Domain": zone, **period}), "price.amount")
            market = {"market": "Day-ahead", "region": p.zone, "currency": "EUR", "delivery_period": "hour", "product": "Day-ahead auction"}
            return Fetched([Points(f"{p.zone.lower()}.price.day_ahead", f"Day-ahead price, {p.zone}", "price", "EUR/MWh", values, p.zone, market=market, limits=(-500.0, 5000.0))])
        values = entsoe_points(c.text("api", {"documentType": "A65", "processType": "A16", "outBiddingZone_Domain": zone, **period}), "quantity")
        return Fetched([Points(f"{p.zone.lower()}.demand", f"Total load, {p.zone}", "demand", "MW", values, p.zone, limits=(0.0, 150000.0))])

    return fetch


def _entsoe_key(r: httpx.Request, key: str) -> None:
    r.url = r.url.copy_merge_params({"securityToken": key})


# --- Weather ---


class Weather(Window):
    latitude: float = Field(54.5, title="Latitude", ge=-90, le=90)
    longitude: float = Field(1.5, title="Longitude", ge=-180, le=180)
    name: str = Field("Site", title="Name of the place")


class _Hourly(Loose):
    time: list[str]
    wind_speed_100m: list[float | None]
    shortwave_radiation: list[float | None]
    temperature_2m: list[float | None]


class _WeatherReply(Loose):
    hourly: _Hourly


WEATHER = (("wind_speed_100m", "wind_speed", "Wind speed at 100 m", "m/s", (0.0, 60.0)), ("shortwave_radiation", "irradiance", "Global horizontal irradiance", "W/m2", (0.0, 1400.0)), ("temperature_2m", "temperature", "Air temperature", "°C", (-60.0, 55.0)))


def _weather(past: bool) -> Any:
    def fetch(c: Client, p: Weather) -> Fetched:
        start, end = p.period(24 * 7, -24 * 6) if past else p.period(48, 48)
        common = {"latitude": p.latitude, "longitude": p.longitude, "hourly": ",".join(w[0] for w in WEATHER), "wind_speed_unit": "ms", "timezone": "UTC", "start_date": f"{start:%Y-%m-%d}", "end_date": f"{end:%Y-%m-%d}"}
        path = "https://archive-api.open-meteo.com/v1/archive" if past else "v1/forecast"
        h = c.json(path, _WeatherReply, common).hourly
        times = [when(t) for t in h.time]
        where = f"{p.latitude:.2f},{p.longitude:.2f}"
        return Fetched([
            Points(f"weather.{where}.{quantity}{'' if past else '.forecast'}", f"{title}, {p.name}", quantity, unit, [(t, v) for t, v in zip(times, getattr(h, column), strict=True) if t], where, 60, forecast=not past, limits=limits)
            for column, quantity, title, unit, limits in WEATHER
        ])  # fmt: skip

    return fetch


# --- OpenStreetMap ---


class Box(Window):
    south: float = Field(54.4, title="South", ge=-90, le=90)
    west: float = Field(-1.5, title="West", ge=-180, le=180)
    north: float = Field(54.8, title="North", ge=-90, le=90)
    east: float = Field(-0.8, title="East", ge=-180, le=180)


class _Element(Loose):
    type: str
    id: int
    lat: float | None = None
    lon: float | None = None
    center: dict[str, float] | None = None
    geometry: list[dict[str, float]] | None = None
    tags: dict[str, str] = Field(default_factory=dict)


class _OverpassReply(Loose):
    elements: list[_Element]


def _osm(c: Client, p: Box) -> Fetched:
    if (p.north - p.south) * (p.east - p.west) > 4 or p.north <= p.south or p.east <= p.west:
        raise ConnectorError("The box must be smaller than 4 square degrees, with south below north and west before east")
    box = f"({p.south},{p.west},{p.north},{p.east})"
    query = f'[out:json][timeout:25];(nwr["power"~"^(plant|substation)$"]{box};way["power"~"^(line|cable)$"]["voltage"]{box};);out tags center geom 4000;'
    reply = c.request("POST", "api/interpreter", data={"data": query})
    try:
        found = _OverpassReply.model_validate_json(reply.content).elements
    except ValueError:
        raise ConnectorError("The answer of OpenStreetMap does not have the expected form") from None
    out = []
    for e in found:
        kind = e.tags.get("power", "")
        properties = {"power": kind, "voltage_kv": max((number(v) or 0) / 1000 for v in e.tags.get("voltage", "0").split(";")), "operator": e.tags.get("operator", ""), "source": e.tags.get("plant:source", ""), "output": e.tags.get("plant:output:electricity", ""), "osm": f"{e.type}/{e.id}"}
        name = e.tags.get("name") or f"{kind.title()} {e.id}"
        if e.geometry and kind in ("line", "cable"):
            out.append({"type": "Feature", "geometry": {"type": "LineString", "coordinates": [[g["lon"], g["lat"]] for g in e.geometry]}, "properties": {**properties, "name": name}})
            continue
        at = {"lat": e.lat, "lon": e.lon} if e.lat is not None else e.center or (e.geometry[0] if e.geometry else None)
        if at and at.get("lon") is not None:
            out.append(feature(float(at["lon"]), float(at["lat"]), name, properties))  # type: ignore[arg-type]
    return Fetched(places=[Places("OpenStreetMap power infrastructure", out)])


# --- A source with JSON or CSV over HTTPS ---


class AnyTable(Window):
    url: str = Field(title="Address (https)")
    rows: str = Field("", title="Path to the rows in a JSON answer, for example data.items")
    time: str = Field(title="Field with the time")
    value: str = Field(title="Field with the value")
    name: str = Field(title="Name of the series", min_length=1)
    quantity: str = Field("price", title="Quantity")
    unit: str = Field("GBP/MWh", title="Unit")
    dataset: str = "custom"


def _any(c: Client, p: AnyTable) -> Fetched:
    reply = c.request("GET", p.url)
    if "json" in reply.headers.get("content-type", "") or reply.text.lstrip()[:1] in "[{":
        found: Any = json.loads(reply.text)
        for part in filter(None, p.rows.split(".")):
            found = found.get(part) if isinstance(found, dict) else None
        if not isinstance(found, list) or not all(isinstance(r, dict) for r in found):
            raise ConnectorError("There is no list of rows at this path")
        rows = found
    else:
        rows = list(csv.DictReader(io.StringIO(reply.text)))
    points = _table_points(rows, p, "custom")
    points.key = "custom." + re.sub(r"[^a-z0-9]+", "-", p.name.lower()).strip("-")
    return Fetched([points])


def _bearer(r: httpx.Request, key: str) -> None:
    r.headers["Authorization"] = f"Bearer {key}"


def _ckan_key(r: httpx.Request, key: str) -> None:
    r.headers["Authorization"] = key


def _via(feed: str, **parameters: Any) -> Any:
    """Test a connector by reading a small piece of one of its feeds."""

    def test(c: Client) -> str:
        f = c.connector.feed(feed)
        got = f.fetch(c, f.parameters(**parameters))
        n = sum(len(s.values) for s in got.series) + sum(len(x.features) for x in got.places)
        if not n:
            raise ConnectorError(f"{c.connector.title} answered, but without data")
        return f"{f.title}: {n} values read"

    return test


def _genii(key: str, title: str, setting: str) -> Connector:
    def test(c: Client) -> str:
        if not c.options.get("base"):
            raise ConnectorError(f"{title} is not configured. Set {setting} to its address")
        c.request("GET", "health")
        return f"{title} answers"

    return Connector(key, title, "GENII", "", "Internal", f"Hands results to {title}. No {title} service is part of this repository, so this stays unconfigured until an address is set.", auth="optional_key", key_help="A service token", apply_key=_bearer, test=test, options={"base": "Address of the service"})


OGL = "Open Government Licence v3.0"
CONNECTORS: dict[str, Connector] = {
    c.key: c
    for c in (
        Connector("carbon_intensity", "Carbon Intensity API", "NESO", "https://carbonintensity.org.uk", "CC BY 4.0", "Carbon intensity and generation mix of Great Britain, measured and forecast.", "https://api.carbonintensity.org.uk", per_minute=30, test=_via("intensity"),
            feeds=(Feed("intensity", "Carbon intensity", "Every 30 minutes", Window, _intensity), Feed("mix", "Generation mix", "Every 30 minutes", Window, _mix))),
        Connector("elexon", "Elexon Insights", "Elexon", "https://bmrs.elexon.co.uk", "BMRS Data Licence", "Generation by fuel, interconnector flows, frequency, demand and prices of the balancing mechanism.", "https://data.elexon.co.uk/bmrs/api/v1", per_minute=60, test=_via("frequency"),
            feeds=(Feed("fuel", "Generation by fuel and interconnector", "Every 5 minutes", Window, _fuel), Feed("frequency", "System frequency", "Every 15 seconds", Window, _frequency), Feed("demand", "National demand", "Every 30 minutes", Window, _demand), Feed("market_index", "Market index price", "Every 30 minutes", Window, _index), Feed("system_price", "System price and imbalance", "Every 30 minutes", Window, _system_price))),
        Connector("neso", "NESO Data Portal", "National Energy System Operator", "https://www.neso.energy/data-portal", "NESO Open Data Licence", "Demand data, embedded generation, constraints and connection registers.", "https://api.neso.energy", per_minute=2, test=_ckan_test, feeds=(CKAN_FEED,)),
        Connector("entsoe", "ENTSO-E Transparency Platform", "ENTSO-E", "https://transparency.entsoe.eu", "ENTSO-E terms of use", "Day-ahead prices and load of European bidding zones.", "https://web-api.tp.entsoe.eu", auth="key", key_help="Request a security token in the account settings of the Transparency Platform.", per_minute=60, apply_key=_entsoe_key, test=_via("price"),
            feeds=(Feed("price", "Day-ahead prices", "Daily", EntsoeWindow, _entsoe("price")), Feed("load", "Total load", "Hourly", EntsoeWindow, _entsoe("load")))),
        Connector("open_meteo", "Open-Meteo", "Open-Meteo", "https://open-meteo.com", "CC BY 4.0, non-commercial without a contract", "Wind at 100 m, irradiance and temperature: forecast and reanalysis.", "https://api.open-meteo.com", per_minute=60, test=_via("forecast"),
            feeds=(Feed("forecast", "Weather forecast", "Hourly", Weather, _weather(False)), Feed("history", "Weather of the past (reanalysis)", "Daily, five days behind", Weather, _weather(True)))),
        Connector("osm", "OpenStreetMap", "OpenStreetMap contributors", "https://www.openstreetmap.org", "ODbL 1.0", "Mapped power stations, substations and lines, as a map layer.", "https://overpass-api.de", per_minute=6, test=_via("power"), feeds=(Feed("power", "Power infrastructure in a box", "Continuous", Box, _osm),)),
        Connector("ukpn", "UK Power Networks", "UK Power Networks", "https://ukpowernetworks.opendatasoft.com", "CC BY 4.0 for most datasets", "Open data of the distribution networks of London, the East and the South East.", "https://ukpowernetworks.opendatasoft.com", auth="optional_key", key_help="Some datasets need a key from the portal account.", apply_key=_ods_key, test=_ods_test, feeds=ODS_FEEDS),
        Connector("enwl", "Electricity North West", "SP Electricity North West", "https://electricitynorthwest.opendatasoft.com", "CC BY 4.0 for most datasets", "Open data of the distribution network of the North West.", "https://electricitynorthwest.opendatasoft.com", auth="optional_key", key_help="Some datasets need a key from the portal account.", apply_key=_ods_key, test=_ods_test, feeds=ODS_FEEDS),
        Connector("spen", "SP Energy Networks", "SP Energy Networks", "https://spenergynetworks.opendatasoft.com", "SPEN Open Data Licence", "Open data of the networks of central Scotland, Merseyside and North Wales.", "https://spenergynetworks.opendatasoft.com", auth="optional_key", key_help="Some datasets need a key from the portal account.", apply_key=_ods_key, test=_ods_test, feeds=ODS_FEEDS),
        Connector("npg", "Northern Powergrid", "Northern Powergrid", "https://northernpowergrid.opendatasoft.com", "Open data licence of the portal", "Open data of the distribution networks of the North East and Yorkshire.", "https://northernpowergrid.opendatasoft.com", auth="optional_key", key_help="Some datasets need a key from the portal account.", apply_key=_ods_key, test=_ods_test, feeds=ODS_FEEDS),
        Connector("ssen", "Scottish and Southern Electricity Networks", "SSEN", "https://data.ssen.co.uk", "Open data licence of the portal", "Open data of the networks of the north of Scotland and central southern England.", "https://data-api.ssen.co.uk", auth="optional_key", key_help="Some datasets need a key.", apply_key=_ckan_key, test=_ckan_test, feeds=(CKAN_FEED,)),
        Connector("nged", "National Grid Electricity Distribution", "National Grid", "https://connecteddata.nationalgrid.co.uk", "Open data licence of the portal", "Open data of the distribution networks of the Midlands, the South West and South Wales.", "https://connecteddata.nationalgrid.co.uk", auth="key", key_help="Create an API token in the Connected Data portal.", apply_key=_ckan_key, test=_ckan_test, feeds=(CKAN_FEED,)),
        Connector("custom", "Other market or fuel data", "Your supplier", "", "Your contract", "Reads a table in JSON or CSV over HTTPS, for market, fuel or carbon prices you have a licence for.", auth="optional_key", key_help="Sent as a bearer token.", apply_key=_bearer, feeds=(Feed("table", "A table over HTTPS", "Depends on the source", AnyTable, _any),)),
        Connector("desnz", "Department for Energy Security and Net Zero", "DESNZ", "https://www.gov.uk/government/organisations/department-for-energy-security-and-net-zero", OGL, "Energy statistics, conversion factors and fuel price assumptions. Published as files: download them and import the table.", access="files"),
        Connector("ofgem", "Ofgem", "Ofgem", "https://www.ofgem.gov.uk/energy-data-and-research", OGL, "Price cap, network price control and market indicators. Published as files: download them and import the table.", access="files"),
        Connector("national_grid", "National Grid Electricity Transmission", "National Grid", "https://www.nationalgrid.com/electricity-transmission", "Terms of the publication", "Network data of the Electricity Ten Year Statement. Published as files: import networks as MATPOWER or GENII JSON, and tables as CSV.", access="files"),
        _genii("genii_finance", "GENII FINANCE", "GENII_ENERGY_GENII_FINANCE_URL"),
        _genii("genii_enterprise", "GENII ENTERPRISE", "GENII_ENERGY_GENII_ENTERPRISE_URL"),
    )
}  # fmt: skip


def read_csv(text: str, time: str, value: str) -> list[tuple[datetime, float | None]]:
    """A table somebody uploads: two columns of it."""
    try:
        dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t")
    except csv.Error:
        dialect = csv.excel
    rows = list(csv.DictReader(io.StringIO(text.lstrip("﻿")), dialect=dialect))
    if not rows:
        raise ConnectorError("The file has no rows")
    for column in (time, value):
        if column not in rows[0]:
            raise ConnectorError(f"The file has no column '{column}'. It has: {', '.join(k for k in rows[0] if k)}")
    out = [(t, number(r[value])) for r in rows if (t := when(r[time]))]
    if not out:
        raise ConnectorError(f"The column '{time}' holds no times that can be read")
    return sorted(out)


__all__ = ["CONNECTORS", "UTC", "read_csv"]
