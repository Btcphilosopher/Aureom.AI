"""Integration test setup: a fresh PostGIS database with the demo market, and the real Rust engines.

Needs PostgreSQL with PostGIS, Redis, and `cargo build --release` in services/. Override
PF_TEST_DATABASE_URL and PF_REDIS_URL to point elsewhere.
"""

import datetime as dt
import hashlib
import hmac
import os
import socket
import subprocess
import time
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
os.environ["PF_DATABASE_URL"] = os.environ.get(
    "PF_TEST_DATABASE_URL", "postgresql+psycopg://polski:polski@localhost:5432/polski_freight_test"
)
os.environ.setdefault("PF_REDIS_URL", "redis://localhost:6379/9")
os.environ["PF_DOCUMENT_DIR"] = str(ROOT / "var" / "test-documents")
os.environ["PF_PUBLIC_TRACKING_PER_MINUTE"] = "1000"

import httpx  # noqa: E402
import pytest  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select, text  # noqa: E402

from backend.core import events  # noqa: E402
from backend.core.config import settings  # noqa: E402
from backend.core.db import SessionLocal, engine  # noqa: E402
from backend.core.models import Location  # noqa: E402
from backend.main import app  # noqa: E402
from database.seed import DEMO_PASSWORD, demo_market, reference_data  # noqa: E402

API = "/api/v1"
PASSWORD = "correct-horse-battery"


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session", autouse=True)
def engines():
    """Own copies of both engines, so tests never depend on what else is running."""
    processes = []
    for name in ("matching_engine", "route_engine"):
        binary, port = ROOT / "services/target/release" / name, _free_port()
        if not binary.exists():
            pytest.exit(f"{binary} is missing: run `cargo build --release` in services/", 1)
        processes.append(subprocess.Popen([binary], env=os.environ | {"PORT": str(port)}, stdout=subprocess.DEVNULL))
        setattr(settings(), f"{name}_url", f"http://127.0.0.1:{port}")
        for _ in range(100):
            try:
                httpx.get(f"http://127.0.0.1:{port}/health")
                break
            except httpx.ConnectError:
                time.sleep(0.05)
    yield
    for process in processes:
        process.terminate()
        process.wait()


@pytest.fixture(scope="session", autouse=True)
def database(engines):
    assert engine.url.database.endswith("_test"), "refusing to reset a database not named *_test"
    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))
    command.upgrade(Config(ROOT / "alembic.ini"), "head")
    events.client.flushdb()
    with SessionLocal() as db:
        reference_data(db)
        demo_market(db)
        db.commit()


@pytest.fixture
def db():
    with SessionLocal() as session:
        yield session


@pytest.fixture(autouse=True)
def fresh_rate_limits():
    for key in events.client.scan_iter("pf:rate:*"):
        events.client.delete(key)


class Actor:
    """A signed-in user with a small HTTP vocabulary. Unexpected statuses fail with the response body."""

    def __init__(self, client: TestClient, tokens: dict, lang: str = "pl"):
        self.client, self.tokens = client, tokens
        self.headers = {"Authorization": f"Bearer {tokens['access_token']}", "Accept-Language": lang}
        self.profile = self.get("/auth/me")

    @property
    def company_id(self) -> str:
        return self.profile["company_id"]

    def call(self, method: str, path: str, expect: int, **kwargs):
        response = self.client.request(method, API + path, headers=self.headers, **kwargs)
        assert response.status_code == expect, f"{method} {path}: {response.status_code} {response.text}"
        is_json = response.content and response.headers.get("content-type", "").startswith("application/json")
        return response.json() if is_json else response.content

    def get(self, path: str, expect: int = 200, **params):
        return self.call("GET", path, expect, params=params)

    def post(self, path: str, body: dict | None = None, expect: int = 200, **kwargs):
        return self.call("POST", path, expect, json=body or {}, **kwargs)

    def put(self, path: str, body: dict, expect: int = 200):
        return self.call("PUT", path, expect, json=body)

    def upload(self, shipment_id: str, kind: str, content: bytes, expect: int = 201):
        return self.call(
            "POST",
            f"/shipments/{shipment_id}/documents",
            expect,
            data={"kind": kind},
            files={"file": ("document.pdf", content)},
        )


@pytest.fixture(scope="session")
def client(database):
    # A plain client, not a context manager: the app has no lifespan events.
    return TestClient(app, raise_server_exceptions=False)


@pytest.fixture(scope="session")
def login(client):
    cache: dict[str, Actor] = {}

    def sign_in(name: str) -> Actor:
        if name not in cache:
            response = client.post(
                f"{API}/auth/login", json={"email": f"{name}@demo.example", "password": DEMO_PASSWORD}
            )
            assert response.status_code == 200, response.text
            cache[name] = Actor(client, response.json())
        return cache[name]

    return sign_in


@pytest.fixture(scope="session")
def admin(login):
    return login("admin")


@pytest.fixture
def new_company(client, admin):
    """Registers a company; verified by the administrator unless told otherwise."""

    def create(kind: str, *, verified: bool = True, credit: float | None = None, lang: str = "pl") -> Actor:
        tag = uuid.uuid4().hex[:10]
        year = dt.date.today() + dt.timedelta(days=400)
        body = {
            "email": f"{tag}@demo.example",
            "password": PASSWORD,
            "full_name": "Test Person",
            "company_name": f"Test {kind} {tag}",
            "company_kind": kind,
            "city": "Warszawa",
            "vat_id": f"PL{tag}",
            "currency": "EUR",
        }
        if kind in ("carrier", "forwarder", "rail_operator"):
            body["carrier"] = {
                "licence_no": "TEST-1",
                "licence_valid_until": str(year),
                "insurance_policy_no": "TEST-2",
                "insurance_amount": 250000,
                "insurance_valid_until": str(year),
            }
        response = client.post(f"{API}/auth/register", json=body)
        assert response.status_code == 201, response.text
        actor = Actor(client, response.json(), lang)
        actor.email = body["email"]
        if verified:
            admin.post(
                f"/companies/{actor.company_id}/verification",
                {"verification": "verified", "evidence": "register extract"},
            )
        if credit is not None:
            admin.put(f"/companies/{actor.company_id}/credit", {"credit_limit": credit, "payment_terms_days": 30})
        return actor

    return create


@pytest.fixture(scope="session")
def place(database):
    with SessionLocal() as db:
        return {x.name_en: str(x.id) for x in db.scalars(select(Location).where(Location.company_id.is_(None)))}


def hours(n: float) -> str:
    return (dt.datetime.now(dt.UTC) + dt.timedelta(hours=n)).isoformat()


@pytest.fixture
def cargo(place):
    """The brief's example: 12 tonnes, Warsaw to Berlin, €1,150."""

    def build(**changes) -> dict:
        return {
            "origin_id": place["Warsaw"],
            "destination_id": place["Berlin"],
            "collect_at": hours(24),
            "deliver_by": hours(60),
            "description": "Furniture",
            "weight_kg": 12000,
            "volume_m3": 56,
            "pallets": 22,
            "vehicle_types": ["curtainsider"],
            "price": 1150,
            "currency": "EUR",
        } | changes

    return build


def vehicle_body(**changes) -> dict:
    tag, valid = uuid.uuid4().hex.upper(), str(dt.date.today() + dt.timedelta(days=300))
    vin = "".join(c if c not in "IOQ" else "X" for c in tag[:17])
    return {
        "registration": f"X{tag[:6]}",
        "vin": vin,
        "type": "curtainsider",
        "manufacturer": "Volvo",
        "model": "FH",
        "year": 2024,
        "capacity_kg": 18000,
        "volume_m3": 90,
        "pallet_places": 33,
        "consumption_l_100km": 28,
        "equipment": ["gps"],
        "insurance_policy": "TEST",
        "insurance_valid_until": valid,
        "inspection_valid_until": valid,
        "gps_device_ref": f"DEV-{tag[:10]}",
    } | changes


def driver_body(**changes) -> dict:
    valid = str(dt.date.today() + dt.timedelta(days=300))
    return {
        "full_name": "Test Driver",
        "licence_no": "TEST-CE",
        "licence_categories": ["C", "CE"],
        "licence_valid_until": valid,
    } | changes


@pytest.fixture
def fleet():
    """Adds a road-ready vehicle and driver to a carrier."""

    def create(carrier: Actor, vehicle: dict | None = None, driver: dict | None = None) -> tuple[dict, dict]:
        v = carrier.post("/fleet/vehicles", vehicle_body(**(vehicle or {})), 201)
        d = carrier.post("/drivers", driver_body(**(driver or {})), 201)
        for kind in ("tachograph_card", "code_95"):
            carrier.post(f"/drivers/{d['id']}/documents", {"kind": kind, "valid_until": d["licence_valid_until"]}, 201)
        return v, d

    return create


@pytest.fixture
def contract(cargo):
    """Publishes cargo, quotes it and awards it. Returns the contract."""

    def conclude(shipper: Actor, carrier: Actor, **changes) -> dict:
        listing = shipper.post("/cargo", cargo(**changes), 201)
        offer = carrier.post(f"/cargo/{listing['id']}/offers", {}, 201)
        return shipper.post(f"/offers/{offer['id']}/accept")

    return conclude


PDF = b"%PDF-1.4 signed proof of delivery"


def sign(secret: str, body: bytes) -> dict[str, str]:
    return {"X-Signature": hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()}
