"""Loads reference data and, with --demo, a synthetic Polish freight market.

    python -m database.seed              roles, places, tax and fee rules, planning rates
    python -m database.seed --demo       the above plus demo companies, cargo and shipments
    python -m database.seed --reference-admin you@example.com   first administrator

Everything created by --demo belongs to companies flagged `is_synthetic`. Company names,
people, registrations and prices are invented. Exchange rates and fuel prices are
planning values with the source "synthetic"; load real ones before trading.
"""

import argparse
import datetime as dt
import getpass
import json
import math
import random
import uuid
from decimal import Decimal
from pathlib import Path

from geoalchemy2.shape import to_shape
from sqlalchemy import event as sa_event
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.db import SessionLocal, now
from backend.core.deps import Principal
from backend.core.engines import DEFAULTS, fastest, plan_route, road_profile
from backend.core.models import *  # noqa: F403
from backend.core.permissions import ROLES, sync_roles
from backend.core.schemas import lonlat, wkt_point
from backend.core.security import hash_password, reference
from backend.finance.router import suggested_tax_code
from backend.freight.contracts import Authorisation, conclude, lock_open_listing
from backend.pricing.model import CostInputs, costs
from backend.shipments.allocation import save_route
from backend.shipments.documents import cmr_draft, store

DEMO_PASSWORD = "Demo-Freight-2026"
NETWORK = json.loads((Path(__file__).parent / "reference" / "road_network.json").read_text())
ZONES = {
    "GB": "Europe/London",
    "LT": "Europe/Vilnius",
    "LV": "Europe/Riga",
    "EE": "Europe/Tallinn",
    "DE": "Europe/Berlin",
    "FR": "Europe/Paris",
    "NL": "Europe/Amsterdam",
    "BE": "Europe/Brussels",
    "CZ": "Europe/Prague",
    "SK": "Europe/Bratislava",
    "AT": "Europe/Vienna",
    "IT": "Europe/Rome",
    "SE": "Europe/Stockholm",
    "DK": "Europe/Copenhagen",
}
H, D = dt.timedelta(hours=1), dt.timedelta(days=1)


def loading_time(at: dt.datetime) -> dt.datetime:
    """The same day during loading hours, on the half hour."""
    return at.replace(hour=5 + at.hour % 11, minute=30 * (at.minute // 30), second=0, microsecond=0)


def eur(value: float) -> Decimal:
    return Decimal(str(round(value, 2)))


# ---------------------------------------------------------------- reference data


def reference_data(db: Session) -> None:
    """Safe to run repeatedly: existing rows are kept."""
    sync_roles(db)
    if not db.scalar(select(Location.id).where(Location.company_id.is_(None)).limit(1)):
        for place in NETWORK["nodes"] + NETWORK["sites"]:
            db.add(
                Location(
                    name_pl=place["name_pl"],
                    name_en=place["name_en"],
                    country=place["country"],
                    region=place["region"],
                    kind=LocationKind(place["kind"]),
                    point=wkt_point(place["lat"], place["lon"]),
                    time_zone=ZONES.get(place["country"], "Europe/Warsaw"),
                )
            )
    known = set(db.scalars(select(TaxRule.code)))
    check_pl, check_en = " Wymaga potwierdzenia przez doradcę podatkowego.", " To be confirmed by a tax adviser."
    for code, rate, polish, english in (
        ("PL_STANDARD", 23, "Usługa krajowa, stawka podstawowa.", "Domestic service, standard rate."),
        ("DE_STANDARD", 19, "Usługa krajowa w Niemczech.", "Domestic service in Germany."),
        ("CZ_STANDARD", 21, "Usługa krajowa w Czechach.", "Domestic service in Czechia."),
        ("NL_STANDARD", 21, "Usługa krajowa w Holandii.", "Domestic service in the Netherlands."),
        ("PL_INTERNATIONAL_0", 0, "Transport międzynarodowy, stawka 0%.", "International transport, zero rate."),
        (
            "EU_REVERSE_CHARGE",
            0,
            "Odwrotne obciążenie, nabywca w innym kraju UE.",
            "Reverse charge, customer in another EU state.",
        ),
        ("NON_EU", 0, "Nabywca spoza UE.", "Customer outside the EU."),
    ):
        if code not in known:
            db.add(TaxRule(code=code, rate=Decimal(rate), note_pl=polish + check_pl, note_en=english + check_en))
    if not db.scalar(select(FeeRule.id).limit(1)):
        S = RevenueStream
        db.add(FeeRule(stream=S.booking_commission, percent=Decimal("3")))
        db.add(FeeRule(stream=S.booking_commission, account_type=AccountType.premium, percent=Decimal("2.5")))
        db.add(FeeRule(stream=S.booking_commission, account_type=AccountType.enterprise, percent=Decimal("2")))
        for stream, amount in (
            (S.carrier_subscription, 49),
            (S.shipper_subscription, 39),
            (S.premium_listing, 5),
            (S.enterprise_account, 499),
            (S.fleet_subscription, 29),
            (S.tracking_service, 19),
            (S.analytics_subscription, 59),
            (S.api_access, 99),
        ):
            db.add(FeeRule(stream=stream, flat_amount=Decimal(amount)))
    if not db.scalar(select(FxRate.id).limit(1)):
        for currency, rate in (
            ("EUR", "4.2600"),
            ("GBP", "4.9500"),
            ("USD", "3.9200"),
            ("CZK", "0.1700"),
            ("SEK", "0.3800"),
        ):
            db.add(
                FxRate(
                    currency=currency,
                    pln_per_unit=Decimal(rate),
                    valid_on=dt.date.today() - 400 * D,
                    source="synthetic",
                )
            )
    if not db.scalar(select(FuelPrice.id).limit(1)):
        for country, price in {
            "PL": 1.40,
            "DE": 1.58,
            "CZ": 1.42,
            "SK": 1.47,
            "NL": 1.62,
            "BE": 1.64,
            "FR": 1.63,
            "AT": 1.52,
            "IT": 1.66,
            "LT": 1.45,
            "LV": 1.52,
            "EE": 1.47,
            "SE": 1.55,
            "DK": 1.70,
            "GB": 1.66,
        }.items():
            db.add(
                FuelPrice(
                    country=country,
                    eur_per_litre=Decimal(str(price)),
                    valid_on=dt.date.today() - 400 * D,
                    source="synthetic",
                )
            )
    db.flush()


def platform_admin(db: Session, email: str, password: str, *, synthetic: bool = False) -> User:
    platform = db.scalar(select(Company).where(Company.kind == CompanyKind.platform))
    if platform is None:
        platform = Company(
            legal_name="POLSKI TECHNOLOGIES",
            kind=CompanyKind.platform,
            country="PL",
            city="Warszawa",
            vat_id="PLATFORM",
            verification=Verification.verified,
            verified_at=now(),
            is_synthetic=synthetic,
            currency="EUR",
        )
        db.add(platform)
    user = User(email=email.lower(), full_name="Administrator", password_hash=hash_password(password))
    db.add(user)
    db.flush()
    db.add(CompanyAccount(user_id=user.id, company_id=platform.id, role_id=sync_roles(db)["platform_admin"].id))
    return user


# ---------------------------------------------------------------- demo market

CARRIERS = [  # name, city, account type, share of late deliveries, location sharing
    ("Wisła Trans Demo", "Warszawa", "premium", 0.04, "exact"),
    ("Bałtyk Cargo Demo", "Gdańsk", "standard", 0.08, "approximate"),
    ("Łódzki Fracht Demo", "Łódź", "standard", 0.10, "approximate"),
    ("Wielkopolska Spedycja Demo", "Poznań", "enterprise", 0.03, "exact"),
    ("Odra Logistyka Demo", "Wrocław", "standard", 0.15, "approximate"),
    ("Tatry Przewozy Demo", "Kraków", "premium", 0.07, "approximate"),
    ("Śląsk Transport Demo", "Katowice", "standard", 0.12, "approximate"),
    ("Podlasie Truck Demo", "Białystok", "standard", 0.22, "none"),
    ("Roztocze Trans Demo", "Lublin", "standard", 0.18, "approximate"),
    ("Pomorze Zachodnie Cargo Demo", "Szczecin", "standard", 0.09, "approximate"),
]
SHIPPERS = [
    ("Fabryka Mebli Jarzębina Demo", "Poznań"),
    ("Huta Szkła Bursztyn Demo", "Kraków"),
    ("Zakłady Mięsne Dolina Demo", "Łódź"),
    ("Elektronika Mazowsze Demo", "Warszawa"),
    ("Chemia Nadodrze Demo", "Wrocław"),
    ("Papiernia Kociewie Demo", "Gdańsk"),
    ("AutoCzęści Silesia Demo", "Katowice"),
]
WAREHOUSES = [
    ("Warszawa", 12000, 8),
    ("Łódź", 18000, 12),
    ("Poznań", 9500, 6),
    ("Wrocław", 11000, 8),
    ("Kraków", 6000, 5),
    ("Gdańsk", 14000, 10),
    ("Katowice", 10500, 7),
    ("Szczecin", 5200, 4),
    ("Lublin", 4100, 3),
    ("Białystok", 3000, 3),
]
FIRST = ["Adam", "Ewa", "Piotr", "Marta", "Tomasz", "Anna", "Jan", "Olga", "Marek", "Zofia", "Paweł", "Irena"]
LAST = ["Przykładowy", "Testowy", "Wzorcowy", "Fikcyjny", "Pokazowy"]
MODELS = {
    "curtainsider": [
        ("Volvo", "FH 460"),
        ("Scania", "R 450"),
        ("DAF", "XF 480"),
        ("MAN", "TGX 18.470"),
        ("Mercedes-Benz", "Actros 1845"),
    ],
    "refrigerated": [("Scania", "R 500"), ("Volvo", "FH 500")],
    "flatbed": [("MAN", "TGX 18.510")],
    "tanker": [("DAF", "CF 450")],
    "box_truck": [("Iveco", "Eurocargo 120"), ("MAN", "TGL 12.250")],
    "van": [("Mercedes-Benz", "Sprinter"), ("Iveco", "Daily")],
    "container": [("Volvo", "FM 460")],
    "specialised": [("Scania", "R 650")],
}
CARGO = {  # vehicle type: description, kg range, m3 range, pallet range, extras
    "curtainsider": [
        ("Meble w paczkach", (6000, 14000), (60, 88), (18, 33)),
        ("Palety z papierem", (18000, 24000), (45, 70), (22, 33)),
        ("Części samochodowe", (8000, 20000), (40, 80), (16, 33)),
        ("Sprzęt AGD", (7000, 12000), (70, 90), (26, 33)),
        ("Opakowania szklane", (15000, 23000), (60, 85), (24, 33)),
    ],
    "refrigerated": [
        ("Mięso chłodzone", (12000, 20000), (40, 70), (20, 33)),
        ("Nabiał", (10000, 20000), (45, 75), (22, 33)),
    ],
    "flatbed": [("Konstrukcje stalowe", (16000, 24000), (30, 60), (0, 0))],
    "tanker": [("Olej roślinny luzem", (20000, 24500), (22, 28), (0, 0))],
    "box_truck": [("Elektronika", (2000, 5500), (15, 38), (6, 16))],
    "van": [("Pilna przesyłka części", (300, 1100), (3, 12), (1, 4))],
    "container": [("Kontener 40' – tekstylia", (12000, 24000), (50, 66), (0, 20))],
}
# Relative demand for the lanes that dominate the synthetic market.
LANES = [
    ("WAW", "BER", 10),
    ("WAW", "GDN", 7),
    ("POZ", "BER", 9),
    ("WRO", "PRG", 7),
    ("KTW", "PRG", 6),
    ("GDN", "PRG", 4),
    ("KRK", "WAW", 6),
    ("LOD", "BER", 6),
    ("LOD", "AMS", 5),
    ("POZ", "AMS", 5),
    ("BER", "WAW", 5),
    ("BER", "POZ", 5),
    ("AMS", "POZ", 4),
    ("PRG", "WRO", 4),
    ("GDN", "WAW", 6),
    ("WRO", "BER", 5),
    ("KTW", "GDN", 4),
    ("KRK", "PRG", 3),
    ("WAW", "KRK", 6),
    ("LOD", "GDN", 4),
    ("GDN", "KTW", 5),
    ("KTW", "WAW", 5),
    ("WAW", "VNO", 3),
    ("GDN", "HAM", 4),
    ("WRO", "NUE", 4),
    ("KTW", "VIE", 3),
    ("POZ", "PAR", 3),
    ("LOD", "LON", 2),
    ("LUB", "WAW", 3),
    ("BIA", "WAW", 3),
    ("SZZ", "BER", 4),
    ("KRK", "BTS", 2),
    ("POZ", "WAW", 5),
    ("KTW", "MIL", 2),
    ("GDN", "GOT", 2),
    ("AMS", "WAW", 3),
    ("PRG", "KTW", 3),
    ("HAM", "POZ", 3),
    ("BER", "LOD", 4),
    ("WRO", "KTW", 4),
]


class Demo:
    def __init__(self, db: Session, seed: int):
        self.db, self.rng = db, random.Random(seed)
        self.roles = sync_roles(db)
        by_name = {x.name_pl: x for x in db.scalars(select(Location).where(Location.company_id.is_(None)))}
        self.place = {n["code"]: by_name[n["name_pl"]] for n in NETWORK["nodes"]}
        self.city = {n["name_pl"]: self.place[n["code"]] for n in NETWORK["nodes"]}
        self.password = hash_password(DEMO_PASSWORD)  # one hash: hashing is deliberately slow
        self.serial = 0

    def company(self, name: str, kind: CompanyKind, city: str, **extra) -> Company:
        self.serial += 1
        # Numbers outside the valid Polish checksum, so they cannot belong to a real taxpayer.
        row = Company(
            legal_name=name,
            kind=kind,
            country="PL",
            city=city,
            vat_id=f"PLDEMO{self.serial:05d}",
            is_synthetic=True,
            verification=Verification.verified,
            verified_at=now() - 300 * D,
            currency="EUR",
            registration_no=f"DEMO-{self.serial:05d}",
            **extra,
        )
        self.db.add(row)
        self.db.flush()
        if kind in (CompanyKind.carrier, CompanyKind.forwarder):
            today = dt.date.today()
            self.db.add(
                Carrier(
                    company_id=row.id,
                    licence_no=f"DEMO/LIC/{self.serial:04d}",
                    licence_valid_until=today + dt.timedelta(days=self.rng.randint(300, 1500)),
                    insurance_policy_no=f"DEMO/OCP/{self.serial:04d}",
                    insurance_amount=Decimal(self.rng.choice([100000, 250000, 300000, 500000])),
                    insurance_valid_until=today + dt.timedelta(days=self.rng.randint(90, 360)),
                )
            )
        if kind in (CompanyKind.shipper, CompanyKind.forwarder):
            self.db.add(Shipper(company_id=row.id, credit_limit=Decimal(150000), payment_terms_days=30))
        return row

    def user(self, email: str, name: str, company: Company, role: str, locale: str = "pl") -> User:
        row = User(email=email, full_name=name, password_hash=self.password, locale=locale)
        self.db.add(row)
        self.db.flush()
        self.db.add(CompanyAccount(user_id=row.id, company_id=company.id, role_id=self.roles[role].id))
        return row

    def person(self) -> str:
        return f"{self.rng.choice(FIRST)} {self.rng.choice(LAST)}"

    def vehicle(self, company: Company, kind: str) -> tuple[Vehicle, Driver]:
        rng, (consumption, running, kg, m3, pallets, gross) = self.rng, DEFAULTS[VehicleType(kind)]
        self.serial += 1
        today = dt.date.today()
        make, model = rng.choice(MODELS[kind])
        driver = Driver(
            company_id=company.id,
            full_name=self.person(),
            phone="+48 000 000 000",
            licence_no=f"DEMO{self.serial:06d}",
            licence_categories=["B"] if gross <= 3.5 else ["B", "C"] if gross <= 12 else ["B", "C", "CE"],
            licence_valid_until=today + dt.timedelta(days=rng.randint(200, 1800)),
            languages=rng.sample(["pl", "en", "de", "cs"], 2),
            employed_since=today - dt.timedelta(days=rng.randint(100, 3000)),
            hourly_cost_eur=Decimal(rng.choice([13, 14, 15, 16])),
        )
        self.db.add(driver)
        self.db.flush()
        for doc in ("tachograph_card", "code_95", *(["adr"] if rng.random() < 0.4 or kind == "tanker" else [])):
            self.db.add(
                DriverDocument(
                    driver_id=driver.id,
                    kind=doc,
                    number=f"DEMO-{self.serial}",
                    valid_until=today + dt.timedelta(days=rng.randint(150, 1500)),
                )
            )
        equipment = [
            e
            for e in ("gps", "straps", "pallet_exchange", "tail_lift", "adr")
            if rng.random() < (0.9 if e == "gps" else 0.45)
        ]
        cold = kind == "refrigerated"
        vehicle = Vehicle(
            company_id=company.id,
            registration=f"X{chr(65 + self.serial % 26)} {self.serial:04d}D",
            vin=f"DEM0{self.serial:013d}",
            type=VehicleType(kind),
            manufacturer=make,
            model=model,
            year=rng.randint(2018, 2026),
            capacity_kg=kg,
            volume_m3=Decimal(m3),
            pallet_places=pallets,
            gross_weight_t=Decimal(str(gross)),
            height_m=Decimal("2.70") if gross <= 3.5 else Decimal("4.00"),
            euro_class=rng.choice([5, 6, 6, 6]),
            consumption_l_100km=Decimal(str(round(consumption * rng.uniform(0.94, 1.08), 1))),
            running_cost_eur_km=Decimal(str(running)),
            mileage_km=rng.randint(40000, 780000),
            equipment=equipment + (["atp"] if cold else []),
            temp_min_c=Decimal(-22) if cold else None,
            temp_max_c=Decimal(20) if cold else None,
            insurance_policy=f"DEMO/OC/{self.serial:05d}",
            insurance_valid_until=today + dt.timedelta(days=rng.randint(20, 360)),
            inspection_valid_until=today + dt.timedelta(days=rng.randint(15, 360)),
            gps_device_ref=f"SIM-{self.serial:05d}",
            driver_id=driver.id,
            last_point=self.city[company.city].point,
            last_seen_at=now() - rng.randint(5, 300) * dt.timedelta(minutes=1),
        )
        self.db.add(vehicle)
        self.db.flush()
        self.db.add(
            MaintenanceRecord(
                vehicle_id=vehicle.id,
                kind="Przegląd okresowy",
                scheduled_on=today - dt.timedelta(days=rng.randint(40, 200)),
                completed_on=today - dt.timedelta(days=rng.randint(10, 39)),
                cost=Decimal(rng.randint(800, 4200)),
                mileage_km=vehicle.mileage_km - 5000,
            )
        )
        self.db.add(
            MaintenanceRecord(
                vehicle_id=vehicle.id,
                kind=rng.choice(["Wymiana opon", "Przegląd okresowy", "Legalizacja tachografu"]),
                scheduled_on=today + dt.timedelta(days=rng.randint(5, 120)),
            )
        )
        return vehicle, driver

    def duty(self, driver: Driver) -> None:
        """Ten ordinary working days, well inside the limits."""
        for back in range(10, 0, -1):
            day = (now() - back * D).replace(hour=5, minute=0, second=0, microsecond=0)
            if day.weekday() >= 5 or self.rng.random() < 0.15:
                continue
            first, second = self.rng.uniform(3.2, 4.3) * H, self.rng.uniform(2.2, 4.1) * H
            for kind, start, length in (
                (DutyKind.other_work, day, 0.5 * H),
                (DutyKind.driving, day + 0.5 * H, first),
                (DutyKind.rest, day + 0.5 * H + first, 0.75 * H),
                (DutyKind.driving, day + 1.25 * H + first, second),
            ):
                self.db.add(
                    DutyRecord(
                        driver_id=driver.id, kind=kind, starts_at=start, ends_at=start + length, source="simulated"
                    )
                )

    def driving(self, driver: Driver, minutes: float) -> None:
        """Today's record of a driver who is on the road now, with the break that long driving requires."""
        end, first = now() - dt.timedelta(minutes=2), min(minutes, 255)
        spans = [(DutyKind.driving, first)] + (
            [(DutyKind.rest, 45), (DutyKind.driving, minutes - first)] if minutes > first else []
        )
        start = end - dt.timedelta(minutes=sum(length for _, length in spans))
        for kind, length in spans:
            stop = start + dt.timedelta(minutes=length)
            self.db.add(DutyRecord(driver_id=driver.id, kind=kind, starts_at=start, ends_at=stop, source="simulated"))
            start = stop

    def lane(self) -> tuple[Location, Location]:
        a, b, _ = self.rng.choices(LANES, [w for *_, w in LANES])[0]
        return self.place[a], self.place[b]

    def listing(
        self, shipper: Company, user: User, kind: str, origin: Location, destination: Location, collect: dt.datetime
    ) -> CargoListing:
        rng = self.rng
        name, kg, m3, pallets = rng.choice(CARGO[kind])
        route = fastest(origin, destination, kind=VehicleType(kind))
        km, transit = route["km"], route["total_minutes"] / 60
        rate = {
            "van": 0.75,
            "box_truck": 1.15,
            "refrigerated": 2.0,
            "tanker": 2.05,
            "flatbed": 1.85,
            "specialised": 2.6,
        }.get(kind, 1.75)
        base = (km * rate + 90) * rng.uniform(0.94, 1.16) + (190 if route["ferry_minutes"] else 0)
        pln = origin.country == destination.country == "PL" and rng.random() < 0.5
        price = eur(round(base * (4.26 if pln else 1) / 10) * 10)
        cold = kind == "refrigerated"
        row = CargoListing(
            reference=reference("L"),
            company_id=shipper.id,
            created_by=user.id,
            origin_id=origin.id,
            destination_id=destination.id,
            collect_at=collect,
            deliver_by=(collect + (transit + rng.uniform(5, 14)) * H).replace(minute=0, second=0, microsecond=0),
            description=name,
            weight_kg=rng.randrange(*kg, 100),
            volume_m3=Decimal(rng.randint(*m3)),
            pallets=rng.randint(*pallets),
            vehicle_types=[kind],
            loading_requirements=[rng.choice(["ramp", "side_loading", "rear_loading"])] if kind != "tanker" else [],
            unloading_requirements=[rng.choice(["ramp", "time_slot", "forklift_on_site"])],
            temp_min_c=Decimal(2) if cold else None,
            temp_max_c=Decimal(6) if cold else None,
            price=price if rng.random() < 0.88 else None,
            currency="PLN" if pln else "EUR",
            distance_km=Decimal(str(km)),
            payment_terms_days=rng.choice([14, 30, 30, 45]),
            pricing_model=PricingModel.fixed,
            status=ListingStatus.open,
            premium=rng.random() < 0.1,
        )
        self.db.add(row)
        self.db.flush()
        return row


def demo_market(db: Session, seed: int = 2026) -> None:
    if db.scalar(select(Company.id).where(Company.is_synthetic).limit(1)):
        raise SystemExit("Demo data is already loaded.")

    d = Demo(db, seed)
    rng = d.rng
    platform_admin(db, "admin@demo.example", DEMO_PASSWORD, synthetic=True)
    # -- companies, people, fleets
    carriers, fleet = [], {}
    for i, (name, city, account, late, sharing) in enumerate(CARRIERS):
        c = d.company(
            f"{name} Sp. z o.o.",
            CompanyKind.carrier,
            city,
            account_type=AccountType(account),
            location_sharing=LocationSharing(sharing),
        )
        manager = d.user(
            "przewoznik@demo.example" if i == 0 else f"przewoznik{i + 1}@demo.example", d.person(), c, "carrier_manager"
        )
        carriers.append((c, manager, late))
        kinds = ["curtainsider"] * 3 + rng.sample(
            ["refrigerated", "flatbed", "tanker", "box_truck", "van", "container"], 3
        )
        fleet[c.id] = [
            d.vehicle(c, k)
            for k in (
                ["curtainsider"] * 4 + ["refrigerated", "refrigerated", "box_truck", "van", "container"]
                if i == 0
                else kinds
            )
        ]
        for _, driver in fleet[c.id][:3]:
            d.duty(driver)
    home = carriers[0][0]
    d.user("dyspozytor@demo.example", "Dorota Dyspozytorska (demo)", home, "dispatcher")
    d.user("ksiegowosc@demo.example", "Felicja Finansowa (demo)", home, "finance")
    driver_user = d.user("kierowca@demo.example", fleet[home.id][0][1].full_name, home, "driver")
    fleet[home.id][0][1].user_id = driver_user.id
    shippers = []
    for i, (name, city) in enumerate(SHIPPERS):
        c = d.company(f"{name} S.A.", CompanyKind.shipper, city)
        shippers.append(
            (
                c,
                d.user(
                    "zaladowca@demo.example" if i == 0 else f"zaladowca{i + 1}@demo.example",
                    d.person(),
                    c,
                    "shipper_manager",
                ),
            )
        )
    forwarder = d.company("Mazovia Spedycja Demo Sp. z o.o.", CompanyKind.forwarder, "Warszawa")
    forwarder_user = d.user("spedytor@demo.example", "Seweryn Spedytorski (demo)", forwarder, "forwarder_manager")
    storage = d.company("Magazyny Polskie Demo Sp. z o.o.", CompanyKind.warehouse, "Łódź")
    d.user("magazyn@demo.example", "Mariola Magazynowa (demo)", storage, "warehouse_manager")
    pending = d.company("Nowy Przewoźnik Demo Sp. z o.o.", CompanyKind.carrier, "Radom")
    pending.verification, pending.verified_at = Verification.pending, None
    d.user("nowy@demo.example", d.person(), pending, "carrier_manager")

    # -- two years of market observations: trend, yearly season, December peak, lane mix, fuel cycle
    today = dt.date.today()
    routes = {(a, b): fastest(d.place[a], d.place[b])["km"] for a, b, _ in LANES}
    rows = []
    for back in range(760, 0, -1):
        day = today - dt.timedelta(days=back)
        season = (
            1
            + 0.16 * math.sin(2 * math.pi * (day.timetuple().tm_yday - 100) / 365)
            + (0.22 if day.month in (10, 11) else 0)
            - (0.3 if day.month == 1 else 0)
        )
        weekday = 1.25 if day.weekday() < 5 else 0.3
        fuel = 1.38 + 0.12 * math.sin(back / 110) + rng.gauss(0, 0.008)
        for _ in range(max(round(9 * season * weekday * (1 + 0.12 * (760 - back) / 365) + rng.gauss(0, 1.3)), 0)):
            a, b, _ = rng.choices(LANES, [w for *_, w in LANES])[0]
            kind = rng.choices(
                ["curtainsider", "refrigerated", "flatbed", "tanker", "box_truck", "container"], [60, 14, 7, 5, 8, 6]
            )[0]
            km = routes[a, b]
            kg = rng.randrange(2000, 5600, 100) if kind == "box_truck" else rng.randrange(6000, 24500, 100)
            rate = {
                "curtainsider": 1.18,
                "refrigerated": 1.42,
                "flatbed": 1.30,
                "tanker": 1.50,
                "box_truck": 0.80,
                "container": 1.15,
            }[kind]
            rate += (
                0.29 * (fuel - 1.0) / 0.4
                + 78 / km
                + kg / 24000 * 0.09
                + 0.13 * (season - 1)
                + (0.11 if a not in ("BER", "AMS", "PRG", "HAM") else -0.24)
            )
            rows.append(
                dict(  # noqa: C408 - keyword form keeps this wide row readable
                    id=uuid.uuid4(),
                    observed_on=day,
                    origin_name=d.place[a].name_pl,
                    origin_country=d.place[a].country,
                    origin_region=d.place[a].region,
                    destination_name=d.place[b].name_pl,
                    destination_country=d.place[b].country,
                    vehicle_type=VehicleType(kind),
                    distance_km=Decimal(str(km)),
                    weight_kg=kg,
                    price_eur=eur(km * rate * rng.gauss(1, 0.055)),
                    empty_km=eur(max(rng.gauss(95, 45), 0)),
                    fuel_eur_l=Decimal(str(round(fuel, 3))),
                    source="synthetic",
                )
            )
    db.execute(MarketObservation.__table__.insert(), rows)

    # -- shipments, past and present, built through the same functions the API uses
    def as_principal(user: User, company: Company, role: str) -> Principal:
        return Principal(user, company, role, frozenset(ROLES[role]))

    def event(s: Shipment, status: ShipmentStatus, at: dt.datetime, user: User, company: Company) -> None:
        db.add(
            ShipmentEvent(
                shipment_id=s.id,
                kind="status",
                status=status,
                actor_user_id=user.id,
                actor_company_id=company.id,
                created_at=at,
            )
        )

    # Events written by the shared contract code are dated in the past here; the table cannot be corrected later.
    clock: dict[str, dt.datetime | None] = {"at": None}

    @sa_event.listens_for(ShipmentEvent, "before_insert")
    def backdate(_mapper, _connection, row: ShipmentEvent) -> None:
        if row.created_at is None and clock["at"]:
            row.created_at = clock["at"]

    S = ShipmentStatus
    path = [
        S.awaiting_collection,
        S.collected,
        S.in_transit,
        S.at_destination,
        S.delivered,
        S.awaiting_documentation,
        S.completed,
    ]

    def shipment(
        collect: dt.datetime,
        stop_at: ShipmentStatus,
        *,
        carrier=None,
        pair=None,
        buyer=None,
        lane=None,
        progress: float = 0.0,
        price: Decimal | None = None,
    ) -> Shipment:
        c, manager, late_share = carrier or rng.choice(carriers)
        vehicle, driver = pair or rng.choice(fleet[c.id])
        owner, owner_user = buyer or rng.choice(shippers)
        listing = d.listing(owner, owner_user, vehicle.type.value, *(lane or d.lane()), collect)
        listing.price = price or listing.price or eur(float(listing.distance_km) * 1.8)
        listing.currency = "EUR" if price else listing.currency
        ordered = collect - rng.uniform(1.5, 6) * D
        listing.created_at = ordered
        s = Shipment(
            reference=reference("S"),
            listing_id=listing.id,
            customer_id=owner.id,
            scheduled_collection=collect,
            scheduled_delivery=listing.deliver_by,
            created_at=ordered,
            status=S.quotation_received,
        )
        db.add(s)
        db.flush()
        for status, after in ((S.new_order, 0), (S.awaiting_quotation, 0.01), (S.quotation_received, 1)):
            event(s, status, ordered + after * H, owner_user, owner)
        offer = FreightOffer(
            listing_id=listing.id,
            carrier_id=c.id,
            price=listing.price,
            currency=listing.currency,
            collect_at=collect,
            deliver_at=listing.deliver_by,
            carrier_user_id=manager.id,
            valid_until=ordered + 3 * D,
            created_at=ordered + H,
        )
        db.add(offer)
        db.flush()
        db.add(
            OfferEvent(
                offer_id=offer.id,
                actor_company_id=c.id,
                actor_user_id=manager.id,
                action="submitted",
                price=offer.price,
                currency=offer.currency,
                created_at=ordered + H,
            )
        )
        clock["at"] = ordered + 3 * H
        contract = conclude(
            db,
            lock_open_listing(db, listing.id),
            c,
            price=offer.price,
            currency=offer.currency,
            pricing_model=offer.pricing_model,
            collect_at=collect,
            deliver_at=listing.deliver_by,
            conditions=None,
            basis="award",
            actor=as_principal(owner_user, owner, "shipper_manager"),
            offer=offer,
            shipper_auth=Authorisation(owner_user.id, ordered + 3 * H),
            carrier_auth=Authorisation(manager.id, ordered + H),
        )
        contract.created_at = ordered + 3 * H
        db.flush()
        clock["at"] = None
        if stop_at == S.contract_accepted:
            return s
        if stop_at == S.cancelled:
            s.status = S.cancelled
            event(s, S.cancelled, collect - 4 * H, manager, c)
            fee = db.scalar(select(MarketplaceFee).where(MarketplaceFee.contract_id == contract.id))
            fee.reversed = True
            return s
        s.vehicle_id, s.driver_id = vehicle.id, driver.id
        db.flush()
        db.refresh(s)
        ends = [(lat, lon) for lon, lat in (lonlat(listing.origin.point), lonlat(listing.destination.point))]
        plan = plan_route(ends, road_profile(vehicle))["fastest"]
        transit = plan["total_minutes"] / 60
        s.eta = collect + (1 + transit) * H
        route = save_route(db, s, c, plan)
        late = rng.random() < late_share
        arrive = (
            listing.deliver_by + rng.uniform(1, 9) * H
            if late
            else min(collect + (1 + transit) * H, listing.deliver_by - 0.5 * H)
        )
        collected = collect + rng.uniform(-0.6, 0.8 if not late else 2.5) * H
        times = {
            S.awaiting_collection: ordered + 5 * H,
            S.collected: collected,
            S.in_transit: collected + 0.4 * H,
            S.at_destination: arrive - 0.6 * H,
            S.delivered: arrive,
            S.awaiting_documentation: arrive + 0.01 * H,
            S.completed: arrive + rng.uniform(2, 70 if late else 20) * H,
        }
        for status in path[: path.index(stop_at) + 1]:
            event(s, status, times[status], manager, c)
        s.status = stop_at
        if stop_at in path[1:]:
            s.collected_at = times[S.collected]
        if stop_at in path[4:]:
            s.delivered_at = s.eta = times[S.delivered]
        if stop_at == S.completed:
            finish(s, c, manager, owner, owner_user, vehicle, driver, route, times[S.completed], late)
        elif stop_at in (S.collected, S.in_transit):
            vehicle.status = VehicleStatus.in_transit
            follow(s, vehicle, route, progress)
        return s

    def finish(s, c, manager, owner, owner_user, vehicle, driver, route, done, late) -> None:
        me = as_principal(manager, c, "carrier_manager")
        pod = store(db, s, me, DocumentKind.pod, f"POD-{s.reference}.pdf", cmr_draft(s))
        pod.created_at = done
        fee = db.scalar(select(MarketplaceFee).where(MarketplaceFee.contract_id == s.contract_id))
        fee.earned_on, fee.created_at = done.date(), done
        cost = costs(
            CostInputs(
                distance_km=float(route.distance_km),
                vehicle_type=vehicle.type,
                toll_eur=float(route.toll_eur),
                driving_minutes=route.driving_minutes,
                consumption_l_100km=float(vehicle.consumption_l_100km),
                driver_eur_h=float(driver.hourly_cost_eur),
            )
        )
        for category, amount in (
            (ExpenseCategory.fuel, cost.fuel),
            (ExpenseCategory.toll, cost.toll),
            (ExpenseCategory.driver, cost.driver),
            (ExpenseCategory.vehicle, cost.vehicle),
        ):
            if amount:
                db.add(
                    Expense(
                        company_id=c.id,
                        shipment_id=s.id,
                        vehicle_id=vehicle.id,
                        category=category,
                        amount=eur(amount * rng.uniform(0.95, 1.06)),
                        currency="EUR",
                        incurred_on=s.delivered_at.date(),
                        litres=eur(cost.fuel / 1.4) if category == ExpenseCategory.fuel else None,
                    )
                )
        code = suggested_tax_code(c, owner)
        issued = done.date()
        prefix = f"FV/{issued:%Y/%m}/"
        number = (
            db.scalar(
                select(func.count())
                .select_from(Invoice)
                .where(Invoice.issuer_id == c.id, Invoice.number.startswith(prefix))
            )
            + 1
        )
        net = s.contract.price
        vat = eur(float(net) * 0.23)
        invoice = Invoice(
            number=f"{prefix}{number:04d}",
            issuer_id=c.id,
            recipient_id=owner.id,
            shipment_id=s.id,
            issued_on=issued,
            service_date=s.delivered_at.date(),
            due_on=issued + dt.timedelta(days=s.contract.payment_terms_days),
            currency=s.contract.currency,
            net=net,
            vat=vat,
            gross=net + vat,
            tax_code=code,
            created_at=done,
            lines=[
                InvoiceLine(
                    description=f"Usługa transportowa / Transport service {s.reference}",
                    net=net,
                    vat_rate=Decimal(23),
                    vat=vat,
                )
            ],
        )
        db.add(invoice)
        db.flush()
        paid_on = invoice.due_on + dt.timedelta(days=rng.randint(-8, 12))
        if paid_on < today and rng.random() < 0.92:
            invoice.paid, invoice.status = invoice.gross, InvoiceStatus.paid
            db.add(
                Payment(
                    company_id=c.id,
                    invoice_id=invoice.id,
                    amount=invoice.gross,
                    currency=invoice.currency,
                    received_on=paid_on,
                    title=invoice.number,
                    external_ref=f"DEMO-{uuid.uuid4().hex[:12]}",
                    source="statement",
                    status=PaymentStatus.matched,
                )
            )
        if rng.random() < 0.75:
            top = 4 if late else 5
            db.add(
                CarrierRating(
                    shipment_id=s.id,
                    reviewer_id=owner.id,
                    subject_id=c.id,
                    reliability=rng.randint(top - 1, 5),
                    punctuality=2 if late else rng.randint(4, 5),
                    communication=rng.randint(3, 5),
                    documentation=rng.randint(3, 5),
                    damage_reported=rng.random() < 0.02,
                    created_at=done,
                )
            )
        if rng.random() < 0.5:
            db.add(
                CarrierRating(
                    shipment_id=s.id,
                    reviewer_id=c.id,
                    subject_id=owner.id,
                    reliability=rng.randint(4, 5),
                    punctuality=rng.randint(3, 5),
                    communication=rng.randint(3, 5),
                    documentation=rng.randint(3, 5),
                    payment=rng.randint(3, 5),
                    created_at=done,
                )
            )

    def follow(s, vehicle, route, progress) -> None:
        """A trail of simulated positions up to the vehicle's present place."""
        line, steps = to_shape(db.scalar(select(Route.path).where(Route.id == route.id))), 24
        started = s.collected_at + 0.5 * H
        for i in range(steps + 1):
            point = line.interpolate(progress * i / steps, normalized=True)
            at = started + (now() - dt.timedelta(minutes=2) - started) * (i / steps)
            db.add(
                GPSPosition(
                    vehicle_id=vehicle.id,
                    shipment_id=s.id,
                    point=wkt_point(point.y, point.x),
                    speed_kmh=rng.randint(68, 84),
                    heading=None,
                    recorded_at=at,
                    source="simulated",
                )
            )
        vehicle.last_point, vehicle.last_seen_at = wkt_point(point.y, point.x), at
        s.eta = now() + (1 - progress) * route.driving_minutes * dt.timedelta(minutes=1.15)

    for i in range(95):
        collect = loading_time(now() - rng.uniform(5, 115) * D)
        shipment(
            collect,
            S.cancelled if rng.random() < 0.05 else S.completed,
            carrier=carriers[0] if i % 4 == 0 else None,
            buyer=shippers[0] if i % 5 == 0 else None,
        )
    # The first carrier's fleet has been busy lately, so that its utilisation says something.
    for _ in range(110):
        shipment(loading_time(now() - rng.uniform(4, 32) * D), S.completed, carrier=carriers[0])
    free = {c.id: list(fleet[c.id]) for c, *_ in carriers}
    truck = lambda c: free[c.id].pop(0)
    P = d.place
    live = [
        (0, ("WAW", "BER"), 0.55),
        (0, ("GDN", "PRG"), 0.35),
        (1, ("GDN", "KTW"), 0.7),
        (3, ("POZ", "AMS"), 0.45),
        (4, ("WRO", "PRG"), 0.6),
        (5, ("KRK", "WAW"), 0.3),
        (6, ("KTW", "VIE"), 0.5),
        (9, ("SZZ", "BER"), 0.8),
        (2, ("LOD", "AMS"), 0.2),
    ]
    for n, (i, (a, b), progress) in enumerate(live):
        carrier = carriers[i]
        # Collected long enough ago for the distance covered.
        plan, pair = fastest(P[a], P[b]), truck(carrier[0])
        hours = plan["total_minutes"] / 60 * progress + 1.6
        d.driving(pair[1], plan["driving_minutes"] * progress)
        shipment(
            now() - hours * H,
            S.in_transit,
            carrier=carrier,
            pair=pair,
            buyer=shippers[n % len(shippers)],
            lane=(P[a], P[b]),
            progress=progress,
        )
    for i in (0, 0, 2, 3, 7):
        shipment(
            loading_time(now() + rng.uniform(24, 48) * H),
            S.awaiting_collection,
            carrier=carriers[i],
            pair=truck(carriers[i][0]),
            buyer=shippers[0] if i == 0 else None,
        )
    for i in (0, 4, 8):
        # Contracted but without a vehicle: work for the dispatcher.
        shipment(
            loading_time(now() + rng.uniform(60, 100) * H),
            S.contract_accepted,
            carrier=carriers[i],
            pair=fleet[carriers[i][0].id][2],
            buyer=shippers[i % 7],
        )
    waiting = shipment(
        now() - 30 * H,
        S.awaiting_documentation,
        carrier=carriers[0],
        pair=fleet[home.id][3],
        buyer=shippers[0],
        lane=(P["WAW"], P["KRK"]),
    )
    waiting.status = S.awaiting_documentation

    # -- open exchange
    for i in range(46):
        owner, owner_user = shippers[i % len(shippers)] if i % 9 or not i else (forwarder, forwarder_user)
        kind = rng.choices(
            ["curtainsider", "refrigerated", "flatbed", "tanker", "box_truck", "van", "container"],
            [55, 14, 7, 5, 9, 5, 5],
        )[0]
        a, b = (P["WAW"], P["BER"]) if i < 2 else d.lane()
        listing = d.listing(
            owner,
            owner_user,
            "curtainsider" if i < 2 else kind,
            a,
            b,
            loading_time(now() + rng.uniform(24, 170) * H),
        )
        if i == 0:
            # The worked example from the product brief.
            listing.weight_kg, listing.volume_m3, listing.pallets, listing.price, listing.currency = (
                12000,
                Decimal(56),
                22,
                Decimal(1150),
                "EUR",
            )
        s = Shipment(
            reference=reference("S"),
            listing_id=listing.id,
            customer_id=owner.id,
            scheduled_collection=listing.collect_at,
            scheduled_delivery=listing.deliver_by,
            status=S.awaiting_quotation,
        )
        db.add(s)
        db.flush()
        event(s, S.new_order, now() - 0.02 * H, owner_user, owner)
        event(s, S.awaiting_quotation, now() - 0.01 * H, owner_user, owner)
        bidders = rng.sample(carriers[1:], rng.choice([0, 0, 1, 2, 3])) if i else carriers[2:5]
        for c, manager, _ in bidders:
            price = eur(
                round(float(listing.price or listing.distance_km * Decimal("1.85")) * rng.uniform(0.95, 1.12) / 5) * 5
            )
            offer = FreightOffer(
                listing_id=listing.id,
                carrier_id=c.id,
                price=price,
                currency=listing.currency,
                collect_at=listing.collect_at,
                deliver_at=listing.deliver_by - rng.uniform(0, 4) * H,
                carrier_user_id=manager.id,
                valid_until=listing.collect_at,
            )
            db.add(offer)
            db.flush()
            db.add(
                OfferEvent(
                    offer_id=offer.id,
                    actor_company_id=c.id,
                    actor_user_id=manager.id,
                    action="submitted",
                    price=price,
                    currency=listing.currency,
                )
            )
            s.status = S.quotation_received
        if bidders:
            event(s, S.quotation_received, now(), bidders[0][1], bidders[0][0])
    for c, *_ in carriers:
        for vehicle, _driver in free[c.id][:4]:
            here = (
                d.city[c.city]
                if rng.random() < 0.6
                else P[rng.choice(["WAW", "LOD", "POZ", "WRO", "BER", "PRG", "KTW", "GDN"])]
            )
            goal = (
                P[rng.choice(["BER", "AMS", "PRG", "HAM", "WAW", "GDN", "VIE", "NUE"])] if rng.random() < 0.7 else None
            )
            db.add(
                VehicleAvailability(
                    reference=reference("V"),
                    company_id=c.id,
                    vehicle_id=vehicle.id,
                    current_location_id=here.id,
                    destination_id=goal.id if goal and goal is not here else None,
                    available_from=now() + rng.uniform(-6, 14) * H,
                    available_until=now() + rng.uniform(8, 14) * D,
                    available_weight_kg=vehicle.capacity_kg,
                    available_volume_m3=vehicle.volume_m3,
                    preferred_countries=rng.sample(["DE", "PL", "CZ", "NL", "AT"], 2),
                    rate_per_km=Decimal(
                        str(round(rng.uniform(0.6, 0.8) if vehicle.type == "van" else rng.uniform(1.35, 1.85), 2))
                    ),
                    minimum_charge=Decimal(rng.choice([150, 200, 250, 300])),
                )
            )
            vehicle.last_point = here.point
    for vehicle, _ in free[home.id][-1:]:
        vehicle.status = VehicleStatus.maintenance

    # -- warehouses
    for city, capacity, docks in WAREHOUSES:
        w = Warehouse(
            company_id=storage.id,
            location_id=d.city[city].id,
            name=f"Magazyn Demo {city}",
            pallet_capacity=capacity,
            docks=docks,
            temperature_controlled=rng.random() < 0.4,
            customs_warehouse=city in ("Gdańsk", "Szczecin", "Warszawa"),
        )
        db.add(w)
        db.flush()
        target = capacity * rng.uniform(0.45, 0.88)
        stored = 0
        while stored < target:
            units = min(rng.randint(60, 900), capacity - stored)
            stored += units
            db.add(
                StockUnit(
                    code=reference("H"),
                    warehouse_id=w.id,
                    owner_id=rng.choice(shippers)[0].id,
                    description=rng.choice(CARGO["curtainsider"])[0],
                    pallets=units,
                    weight_kg=units * rng.randint(250, 700),
                    received_at=now() - rng.uniform(1, 40) * D,
                    status=StockStatus.stored,
                )
            )
        for dock in range(1, min(docks, 5) + 1):
            start = (now() + D).replace(hour=6, minute=0, second=0, microsecond=0)
            for _ in range(rng.randint(1, 4)):
                start += rng.randint(0, 3) * H
                db.add(
                    WarehouseBooking(
                        warehouse_id=w.id,
                        company_id=storage.id,
                        direction=rng.choice(list(BookingDirection)),
                        dock=dock,
                        starts_at=start,
                        ends_at=start + 1.5 * H,
                        pallets=rng.randint(10, 33),
                    )
                )
                start += 2 * H

    # -- the forwarder's margin example: 1,800 billed, 1,250 to the carrier, 250 fuel and tolls, 50 handling
    example = shipment(
        now() - 9 * D,
        S.completed,
        carrier=carriers[3],
        pair=fleet[carriers[3][0].id][2],
        buyer=(forwarder, forwarder_user),
        lane=(P["POZ"], P["AMS"]),
        price=Decimal(1250),
    )
    db.add(
        Invoice(
            number=f"FV/{today:%Y/%m}/0001",
            issuer_id=forwarder.id,
            recipient_id=shippers[0][0].id,
            shipment_id=example.id,
            issued_on=today,
            service_date=today,
            due_on=today + 30 * D,
            currency="EUR",
            net=Decimal(1800),
            vat=Decimal(414),
            gross=Decimal(2214),
            tax_code="PL_STANDARD",
            lines=[
                InvoiceLine(
                    description=f"Usługa spedycyjna / Forwarding service {example.reference}",
                    net=Decimal(1800),
                    vat_rate=Decimal(23),
                    vat=Decimal(414),
                )
            ],
        )
    )
    for category, amount in (
        (ExpenseCategory.fuel, 170),
        (ExpenseCategory.toll, 80),
        (ExpenseCategory.administration, 50),
    ):
        db.add(
            Expense(
                company_id=forwarder.id,
                shipment_id=example.id,
                category=category,
                amount=Decimal(amount),
                currency="EUR",
                incurred_on=today,
            )
        )
    # Seeding is not news: nothing here should be delivered.
    db.query(Notification).update({"sent_at": now(), "read_at": now()})
    sa_event.remove(ShipmentEvent, "before_insert", backdate)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--demo", action="store_true")
    parser.add_argument("--reference-admin", metavar="EMAIL")
    options = parser.parse_args()
    with SessionLocal() as db:
        reference_data(db)
        if options.reference_admin:
            platform_admin(db, options.reference_admin, getpass.getpass("Password: "))
        if options.demo:
            demo_market(db)
        db.commit()
    print("Demo market loaded. Accounts: see documentation/DEMO.md" if options.demo else "Reference data loaded.")


if __name__ == "__main__":
    main()
