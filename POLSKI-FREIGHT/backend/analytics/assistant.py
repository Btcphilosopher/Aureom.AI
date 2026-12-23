"""Natural-language assistant for Polish and English questions.

It recognises a fixed set of questions and answers each from the platform's own data
and models. It has no write access: it cannot place offers, sign contracts or pay.
"""

import dataclasses
import re
import unicodedata
from collections.abc import Callable
from typing import Any

from pydantic import BaseModel
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, aliased, selectinload

from backend.analytics import market
from backend.core.db import now
from backend.core.deps import Principal
from backend.core.engines import fastest
from backend.core.models import CargoListing, ListingStatus, Location, LocationKind, VehicleAvailability, VehicleType
from backend.pricing.model import PriceInputs, price
from backend.pricing.router import demand_ratio, fuel_price


class Answer(BaseModel):
    intent: str
    text: str
    columns: list[str] = []
    rows: list[list[Any]] = []
    assumptions: list[str] = []
    sources: list[str] = []


def plain(text: str) -> str:
    folded = unicodedata.normalize("NFKD", text.lower().replace("ł", "l"))
    return "".join(c for c in folded if not unicodedata.combining(c))


# Stems cover both languages and the Polish cases; matched at the start of a word.
COUNTRIES = {
    "PL": ("polsk", "polsc", "poland"),
    "DE": ("niemc", "niemiec", "german"),
    "CZ": ("czech", "czesk"),
    "SK": ("slowac", "slovak"),
    "LT": ("litw", "lithuan"),
    "LV": ("lotw", "latvia"),
    "EE": ("eston",),
    "NL": ("holand", "niderland", "netherland"),
    "BE": ("belgi",),
    "FR": ("franc", "france"),
    "GB": ("angli", "brytan", "britain", "england", "uk"),
    "SE": ("szwec", "sweden"),
    "DK": ("dani", "denmark"),
    "AT": ("austri",),
    "IT": ("wloch", "wlosz", "italy", "italian"),
}
IRREGULAR = {"praga": ("pradz",), "bialystok": ("bialegostok", "bialymstok"), "wieden": ("wiedni",), "lodz": ("lodz",)}
TO = {"to", "do", "towards", "toward", "into", "kierunku", "for", "dla"}
FROM = {
    "from",
    "z",
    "ze",
    "near",
    "pobliza",
    "poblizu",
    "kolo",
    "blisko",
    "okolic",
    "okolicy",
    "okolicach",
    "around",
    "przy",
    "in",
    "w",
    "we",
}


@dataclasses.dataclass
class Query:
    text: str
    origin: Location | None = None
    destination: Location | None = None
    origin_country: str | None = None
    destination_country: str | None = None
    weight_kg: float | None = None
    vehicle_type: VehicleType | None = None


def _stems(name: str) -> tuple[str, ...]:
    base = plain(name)
    stem = base.rstrip("aeiouy") if len(base) > 4 else base
    return (stem, *IRREGULAR.get(base, ()))


def parse(db: Session, question: str) -> Query:
    text = plain(question)
    words = re.findall(r"[a-z]+|\d+(?:[.,]\d+)?", text)
    query = Query(text)
    if weight := re.search(r"(\d+(?:[.,]\d+)?)\s*-?\s*(kg|tonn?e?|ton\w*|t\b)", text):
        amount = float(weight[1].replace(",", "."))
        query.weight_kg = amount if weight[2] == "kg" else amount * 1000
    kinds = {
        VehicleType.refrigerated: ("chlodni", "refriger", "reefer"),
        VehicleType.tanker: ("cystern", "tanker"),
        VehicleType.flatbed: ("platform", "flatbed"),
        VehicleType.container: ("kontener", "container"),
        VehicleType.van: ("busy", "busow", "van"),
        VehicleType.curtainsider: ("plandek", "firank", "curtain"),
    }
    query.vehicle_type = next((k for k, stems in kinds.items() if any(w.startswith(stems) for w in words)), None)

    cities = db.scalars(select(Location).where(Location.kind == LocationKind.city, Location.company_id.is_(None))).all()
    names = [
        (stem, city)
        for city in cities
        for name in {city.name_pl, city.name_en}
        for stem in _stems(name)
        if " " not in stem
    ]
    mentions: list[tuple[int, Location | None, str]] = []
    for i, word in enumerate(words):
        found = [(len(stem), city) for stem, city in names if word.startswith(stem) and len(word) - len(stem) <= 5]
        if found:
            city = max(found, key=lambda f: f[0])[1]
            mentions.append((i, city, city.country))
        elif code := next(
            (
                c
                for c, stems in COUNTRIES.items()
                if any(word.startswith(s) if len(s) > 2 else word == s for s in stems)
            ),
            None,
        ):
            mentions.append((i, None, code))
    unplaced = []
    for i, city, country in mentions:
        before = words[max(i - 2, 0) : i]
        side = next(
            (s for w in reversed(before) for s, group in (("destination", TO), ("origin", FROM)) if w in group), None
        )
        # "od X do Y" and a second "from" both leave the origin that was named first.
        if side is None or getattr(query, side) or getattr(query, f"{side}_country"):
            unplaced.append((city, country))
            continue
        setattr(query, side, city)
        setattr(query, f"{side}_country", country)
    for city, country in unplaced:
        side = (
            "origin" if query.origin_country is None else "destination" if query.destination_country is None else None
        )
        if side:
            setattr(query, side, city)
            setattr(query, f"{side}_country", country)
    return query


def _name(place: Location, en: bool) -> str:
    return place.name_en if en else place.name_pl


def _number(value: float, en: bool, digits: int = 0) -> str:
    text = f"{value:,.{digits}f}"
    return text if en else text.replace(",", "\u00a0").replace(".", ",")


def find_trucks(db: Session, q: Query, me: Principal, en: bool) -> Answer:
    start, goal = aliased(Location), aliased(Location)
    query = (
        select(VehicleAvailability)
        .options(selectinload(VehicleAvailability.company))
        .join(
            start,
            start.id == func.coalesce(VehicleAvailability.next_location_id, VehicleAvailability.current_location_id),
        )
        .outerjoin(goal, goal.id == VehicleAvailability.destination_id)
        .where(VehicleAvailability.status == ListingStatus.open, VehicleAvailability.available_until > now())
    )
    radius = 150
    if q.origin:
        query = query.where(func.ST_DWithin(start.point, q.origin.point, radius * 1000)).order_by(
            func.ST_Distance(start.point, q.origin.point)
        )
    elif q.origin_country:
        query = query.where(start.country == q.origin_country)
    if q.destination_country:
        query = query.where(
            or_(
                goal.country == q.destination_country,
                VehicleAvailability.preferred_countries.contains([q.destination_country]),
            )
        )
    if q.weight_kg:
        query = query.where(VehicleAvailability.available_weight_kg >= q.weight_kg)
    rows = [r for r in db.scalars(query.limit(100)) if q.vehicle_type in (None, r.vehicle.type)][:20]
    place = _name(q.origin, en) if q.origin else q.origin_country or ("anywhere" if en else "dowolnym miejscu")
    text = (
        f"{len(rows)} available vehicles near {place}"
        + (f" heading for {q.destination_country}" if q.destination_country else "")
        + "."
        if en
        else f"Dostępne pojazdy w pobliżu ({place})"
        + (f", kierunek {q.destination_country}" if q.destination_country else "")
        + f": {len(rows)}."
    )
    return Answer(
        intent="find_trucks",
        text=text,
        columns=["reference", "carrier", "vehicle_type", "location", "available_from", "weight_kg", "rate_per_km"],
        rows=[
            [
                r.reference,
                r.company.legal_name,
                r.vehicle.type,
                _name(r.start, en),
                r.available_from,
                r.available_weight_kg,
                f"{r.rate_per_km:.2f} {r.currency}",
            ]
            for r in rows
        ],
        assumptions=[
            f"Search radius {radius} km in a straight line."
            if en
            else f"Promień wyszukiwania {radius} km w linii prostej.",
            "Direction is the destination or preferred country the carrier declared."
            if en
            else "Kierunek to cel lub preferowany kraj podany przez przewoźnika.",
        ],
        sources=["marketplace listings"],
    )


def find_cargo(db: Session, q: Query, me: Principal, en: bool) -> Answer:
    origin, goal = aliased(Location), aliased(Location)
    query = (
        select(CargoListing)
        .join(origin, origin.id == CargoListing.origin_id)
        .join(goal, goal.id == CargoListing.destination_id)
        .where(CargoListing.status == ListingStatus.open, CargoListing.collect_at > now())
    )
    if q.origin:
        query = query.where(func.ST_DWithin(origin.point, q.origin.point, 150_000))
    elif q.origin_country:
        query = query.where(origin.country == q.origin_country)
    if q.destination:
        query = query.where(func.ST_DWithin(goal.point, q.destination.point, 150_000))
    elif q.destination_country:
        query = query.where(goal.country == q.destination_country)
    rows = db.scalars(query.order_by(CargoListing.collect_at).limit(20)).all()
    return Answer(
        intent="find_cargo",
        text=f"{len(rows)} matching loads are open." if en else f"Otwarte ładunki spełniające kryteria: {len(rows)}.",
        columns=["reference", "route", "collect_at", "weight_kg", "price"],
        rows=[
            [
                r.reference,
                f"{_name(r.origin, en)} → {_name(r.destination, en)}",
                r.collect_at,
                r.weight_kg,
                f"{r.price:.2f} {r.currency}" if r.price else "—",
            ]
            for r in rows
        ],
        assumptions=["Places are matched within 150 km." if en else "Miejscowości dopasowano w promieniu 150 km."],
        sources=["marketplace listings"],
    )


def top_routes(db: Session, q: Query, me: Principal, en: bool) -> Answer:
    days = 7 if re.search(r"week|tydzien|tygodni", q.text) else 30
    result = market.lanes(db, days)
    best = result.lanes[:10]
    text = (
        (
            f"Busiest lane in the last {days} days of data: {best[0].origin} → {best[0].destination} ({best[0].orders} orders)."
            if en
            else f"Największy popyt w ostatnich {days} dniach danych: {best[0].origin} → {best[0].destination} (zleceń: {best[0].orders})."
        )
        if best
        else ("No observations in this period." if en else "Brak obserwacji w tym okresie.")
    )
    return Answer(
        intent="top_routes",
        text=text,
        columns=["route", "orders", "tonnes", "rate_eur_km"],
        rows=[[f"{x.origin} → {x.destination}", x.orders, x.tonnes, x.rate_eur_km] for x in best],
        assumptions=[
            f"The period ends on the latest observation, {result.until}."
            if en
            else f"Okres kończy się na ostatniej obserwacji: {result.until}."
        ],
        sources=result.sources,
    )


def profitability(db: Session, q: Query, me: Principal, en: bool) -> Answer:
    if not (q.origin and q.destination):
        return Answer(
            intent="profitability",
            text="Name both the origin and the destination city."
            if en
            else "Podaj miasto załadunku i miasto rozładunku.",
        )
    weight, kind = q.weight_kg or 20000, q.vehicle_type or VehicleType.curtainsider
    route = fastest(q.origin, q.destination, kind=kind)
    fuel, fuel_source = fuel_price(db, q.origin.country)
    result = price(
        PriceInputs(
            distance_km=route["km"],
            toll_eur=route["toll_eur"],
            driving_minutes=route["driving_minutes"],
            weight_kg=weight,
            vehicle_type=kind,
            fuel_eur_l=fuel,
            demand_ratio=demand_ratio(db, q.origin.country),
        )
    )
    n = lambda v: _number(v, en)
    text = (
        f"{_name(q.origin, en)} → {_name(q.destination, en)}, {n(weight)} kg: {n(route['km'])} km. At a price of €{n(result.price)} the gross contribution is "
        f"€{n(result.gross_contribution)} and the estimated net profit after overheads €{n(result.estimated_net_profit)}."
        if en
        else f"{_name(q.origin, en)} → {_name(q.destination, en)}, {n(weight)} kg: {n(route['km'])} km. Przy cenie {n(result.price)} € marża brutto na pokrycie wynosi "
        f"{n(result.gross_contribution)} €, a szacowany zysk netto po kosztach ogólnych {n(result.estimated_net_profit)} €."
    )
    rows = [
        ["fuel", result.cost.fuel],
        ["toll", result.cost.toll],
        ["driver", result.cost.driver],
        ["vehicle", result.cost.vehicle],
        ["operating_cost", result.cost.operating_cost],
        ["price", result.price],
        ["gross_contribution", result.gross_contribution],
        ["overheads", result.overheads],
        ["marketplace_fee", result.marketplace_fee],
        ["estimated_net_profit", result.estimated_net_profit],
    ]
    notes = (
        [
            f"Diesel €{fuel:.2f}/l.",
            "Driver €15/h, 2 h of loading and unloading.",
            "15 % target margin, 8 % overheads, 3 % platform fee.",
            "Price is a calculated suggestion, not an offer.",
        ]
        if en
        else [
            f"Olej napędowy {_number(fuel, en, 2)} €/l.",
            "Kierowca 15 €/h, 2 h załadunku i rozładunku.",
            "Marża docelowa 15%, koszty ogólne 8%, prowizja 3%.",
            "Cena jest wyliczoną sugestią, a nie ofertą.",
        ]
    )
    if q.weight_kg is None:
        notes.append("Weight not given; 20 t assumed." if en else "Nie podano wagi; przyjęto 20 t.")
    return Answer(
        intent="profitability",
        text=text,
        columns=["item", "eur"],
        rows=rows,
        assumptions=notes,
        sources=["planning network", f"fuel prices: {fuel_source}"],
    )


def best_carriers(db: Session, q: Query, me: Principal, en: bool) -> Answer:
    ranking = market.carrier_ranking(db)[:10]
    text = (
        (
            f"Highest performance score: {ranking[0].name} ({ranking[0].score}/100)."
            if en
            else f"Najwyższa ocena: {ranking[0].name} ({_number(ranking[0].score, en, 1)}/100)."
        )
        if ranking
        else (
            "No carrier has completed enough shipments."
            if en
            else "Żaden przewoźnik nie ma jeszcze wystarczającej liczby przewozów."
        )
    )
    return Answer(
        intent="best_carriers",
        text=text,
        columns=["carrier", "score", "shipments", "on_time"],
        rows=[[r.name, r.score, r.shipments, r.on_time] for r in ranking],
        assumptions=[
            "Punctuality, cancellations, damage, documents and verified reviews, with a prior worth five shipments."
            if en
            else "Punktualność, anulacje, szkody, dokumenty i zweryfikowane opinie, z korektą odpowiadającą pięciu przewozom."
        ],
        sources=["platform shipments", "verified reviews"],
    )


def return_cargo(db: Session, q: Query, me: Principal, en: bool) -> Answer:
    rows = market.imbalance(db, 90)
    ranked = sorted((r for r in rows if r.inbound > r.outbound), key=lambda r: -(r.inbound - r.outbound))[:10]
    text = (
        (
            f"Most trucks finish without onward work in {ranked[0].place}: {ranked[0].inbound} arrivals against {ranked[0].outbound} departures."
            if en
            else f"Najwięcej pojazdów kończy trasę bez ładunku powrotnego w: {ranked[0].place} (przyjazdy {ranked[0].inbound}, wyjazdy {ranked[0].outbound})."
        )
        if ranked
        else ("Arrivals and departures balance." if en else "Przyjazdy i wyjazdy się równoważą.")
    )
    return Answer(
        intent="return_cargo",
        text=text,
        columns=["place", "inbound", "outbound", "surplus"],
        rows=[[r.place, r.inbound, r.outbound, r.inbound - r.outbound] for r in ranked],
        assumptions=[
            "More arriving than departing loads means trucks need return cargo."
            if en
            else "Przewaga przyjazdów nad wyjazdami oznacza zapotrzebowanie na ładunki powrotne.",
            "90 days." if en else "90 dni.",
        ],
        sources=market.sources(db),
    )


def capacity_shortage(db: Session, q: Query, me: Principal, en: bool) -> Answer:
    rows = [r for r in market.regional_balance(db) if r.country == (q.origin_country or "PL")][:10]
    text = (
        (
            f"Greatest shortage: {rows[0].region} ({rows[0].cargo} open loads, {rows[0].vehicles} vehicles)."
            if en
            else f"Największy niedobór: {rows[0].region} (ładunki: {rows[0].cargo}, pojazdy: {rows[0].vehicles})."
        )
        if rows
        else ("No open listings." if en else "Brak otwartych ofert.")
    )
    return Answer(
        intent="capacity_shortage",
        text=text,
        columns=["region", "open_cargo", "open_vehicles", "ratio"],
        rows=[[r.region, r.cargo, r.vehicles, r.ratio] for r in rows],
        assumptions=[
            "Ratio = (open loads + 1) / (open vehicles + 1), now."
            if en
            else "Wskaźnik = (ładunki + 1) / (pojazdy + 1), stan bieżący."
        ],
        sources=["marketplace listings"],
    )


INTENTS: list[tuple[str, Callable[[Session, Query, Principal, bool], Answer]]] = [
    (
        r"profitab|oplacaln|rentown|zysk|koszt\w* (?:przewoz|transport)|cost of (?:a|the)? ?(?:transport|deliver)|how much|ile kosztuje",
        profitability,
    ),
    (r"return (?:cargo|load)|powrotn|bez ladunku|empty", return_cargo),
    (r"shortage|niedob|brak\w* (?:pojazd|przestrz|pojemnos)", capacity_shortage),
    (
        r"best .*(?:carrier|performance)|(?:carrier|przewoznic|przewoznik)\w* .*(?:best|najlep|performance|oce)|najleps\w+ .*przewoz",
        best_carriers,
    ),
    (r"highest .*demand|demand|popyt|najpopularn|najwiecej zlecen|busiest", top_routes),
    (r"truck|vehicle|lorr|pojazd|ciezarow|samochod|chlodni|capacity", find_trucks),
    (r"cargo|load|freight|ladunk|ladunek|zlece", find_cargo),
]
HELP = {
    True: (
        "I can answer questions about available trucks and cargo, lane demand, the profitability of a route, carrier performance, return "
        "loads and regional capacity shortages. Try: “Find available trucks near Warsaw travelling towards Germany.”"
    ),
    False: (
        "Odpowiadam na pytania o dostępne pojazdy i ładunki, popyt na trasach, opłacalność przewozu, wyniki przewoźników, ładunki powrotne "
        "i niedobory pojazdów w regionach. Przykład: „Znajdź dostępne pojazdy koło Warszawy w kierunku Niemiec”."
    ),
}


def answer(db: Session, question: str, me: Principal, lang: str) -> Answer:
    query, en = parse(db, question), lang == "en"
    for pattern, handler in INTENTS:
        if re.search(pattern, query.text):
            return handler(db, query, me, en)
    return Answer(intent="help", text=HELP[en])
