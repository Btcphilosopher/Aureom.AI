from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest

os.environ.setdefault("MPLBACKEND", "Agg")
for name in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "NUMBA_NUM_THREADS"):
    os.environ.setdefault(name, "1")  # Test processes run side by side.

from genii_energy.config import Settings  # noqa: E402
from genii_energy.model.system import EnergySystem  # noqa: E402
from genii_energy.templates import template  # noqa: E402


@pytest.fixture(scope="session")
def region() -> EnergySystem:
    """The demonstration system. Systems are immutable in use, so all tests can share it."""
    return template("british_region")


@pytest.fixture(scope="session")
def region_dispatch(region):
    from genii_energy.studies.core import run_study

    return run_study("generation.dispatch", {"hours": 24}, region)


def _postgres() -> str | None:
    return os.environ.get("GENII_ENERGY_TEST_POSTGRES_URL")


@pytest.fixture(params=["sqlite", pytest.param("postgres", marks=pytest.mark.postgres)])
def database_url(request, tmp_path) -> Iterator[str]:
    """Every platform test runs on SQLite, and on PostgreSQL when an address is given."""
    if request.param == "sqlite":
        yield f"sqlite:///{tmp_path}/test.db"
        return
    base = _postgres()
    if not base:
        pytest.skip("GENII_ENERGY_TEST_POSTGRES_URL is not set")
    import psycopg

    name = f"genii_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(base, autocommit=True) as c:
        c.execute(f'CREATE DATABASE "{name}"')
    try:
        yield f"{base.rsplit('/', 1)[0]}/{name}"
    finally:
        with psycopg.connect(base, autocommit=True) as c:
            c.execute(f'DROP DATABASE "{name}" WITH (FORCE)')


@pytest.fixture
def config(database_url, tmp_path) -> Settings:
    return Settings(_env_file=None, database_url=database_url, home=tmp_path, inline=True, language_model="off")


@pytest.fixture
def app(config):
    from genii_energy.api.app import create_app

    made = create_app(config)
    yield made
    made.state.db.engine.dispose()


PASSWORD = "correct horse battery"


class Person:
    """A signed-in user of the API."""

    def __init__(self, app, email: str, password: str = PASSWORD) -> None:
        from fastapi.testclient import TestClient

        self.http = TestClient(app)
        self.email, self.password = email, password

    def login(self, **more):
        return self.http.post("/api/auth/login", json={"email": self.email, "password": self.password, **more})

    def __getattr__(self, name: str):
        call = getattr(self.http, name)
        return lambda path, *a, **k: call(f"/api{path}", *a, **k)


@pytest.fixture
def admin(app) -> Person:
    p = Person(app, "ada@example.org")
    r = p.post("/auth/setup", json={"organisation": "North Energy", "name": "Ada", "email": p.email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    return p


@pytest.fixture
def join(app, admin):
    """Add a member with a role and sign them in."""

    def make(role: str, email: str | None = None, by: Person | None = None) -> Person:
        email = email or f"{role}@example.org"
        made = (by or admin).post("/members", json={"email": email, "name": role.title(), "role": role})
        assert made.status_code == 201, made.text
        p = Person(app, email, made.json()["temporary_password"])
        assert p.login().status_code == 200
        r = p.post("/auth/password", json={"current": p.password, "new": "seven grey herons at dawn"})
        assert r.status_code == 200, r.text
        p.password = "seven grey herons at dawn"
        p.id = made.json()["id"]
        return p

    return make


@pytest.fixture
def model_id(admin) -> str:
    return admin.post("/models", json={"template": "network_132kv"}).json()["model"]["id"]
