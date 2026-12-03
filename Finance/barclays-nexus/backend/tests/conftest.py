"""Test configuration.

Integration tests run against a real PostgreSQL database (``NEXUS_TEST_DATABASE_URL``, default ``nexus_test``),
rebuilt from migrations once per session and seeded with the synthetic dataset through the service layer.
Tests then create their own uniquely named records, so they do not depend on execution order.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator

import pytest

TEST_DB = os.environ.get(
    "NEXUS_TEST_DATABASE_URL", "postgresql+psycopg://nexus:nexus_dev_only@localhost:5432/nexus_test"
)
os.environ["NEXUS_ENVIRONMENT"] = "test"
os.environ["NEXUS_DATABASE_URL"] = TEST_DB
os.environ["NEXUS_RUN_BACKGROUND_TASKS"] = "false"

PASSWORD = "Nexus-Demo-2026!"


def _db_available() -> bool:
    import psycopg

    try:
        with psycopg.connect(TEST_DB.replace("+psycopg", ""), connect_timeout=3):
            return True
    except Exception:
        return False


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    for item in items:
        if "integration" in item.nodeid.split("/"):
            item.add_marker(pytest.mark.integration)


@pytest.fixture(scope="session")
def database() -> Iterator[str]:
    if not _db_available():
        pytest.skip(f"PostgreSQL not reachable at {TEST_DB}")
    from alembic import command
    from alembic.config import Config

    from nexus.core.db import reset_engine, session_factory
    from nexus.seed import synthetic

    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "migrations"))
    cfg.attributes["database_url"] = TEST_DB
    reset_engine()
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    with session_factory()() as db:
        summary = synthetic.run(db, password=PASSWORD)
    assert summary.transactions > 20
    yield TEST_DB
    reset_engine()


@pytest.fixture(scope="session")
def app(database: str):  # noqa: ANN201
    from nexus.main import app as fastapi_app

    return fastapi_app


@pytest.fixture()
def client(app) -> Iterator:  # noqa: ANN001
    from fastapi.testclient import TestClient

    with TestClient(app) as c:
        yield c


@pytest.fixture()
def db(database: str) -> Iterator:
    from nexus.core.db import session_factory

    with session_factory()() as session:
        yield session


class Api:
    """Thin helper: logs in once per user and issues bearer-authenticated requests."""

    def __init__(self, client) -> None:  # noqa: ANN001
        self.client = client
        self.tokens: dict[str, str] = {}

    def token(self, username: str, password: str = PASSWORD) -> str:
        if username not in self.tokens:
            r = self.client.post("/api/v1/auth/login", json={"username": username, "password": password})
            assert r.status_code == 200, r.text
            self.tokens[username] = r.json()["token"]
        return self.tokens[username]

    def h(self, username: str) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token(username)}"}

    def get(self, username: str, path: str, **kw):  # noqa: ANN003, ANN201
        return self.client.get(path, headers=self.h(username), **kw)

    def post(self, username: str, path: str, json: object = None, **kw):  # noqa: ANN003, ANN201
        return self.client.post(path, headers=self.h(username), json=json, **kw)

    def patch(self, username: str, path: str, json: object = None):  # noqa: ANN201
        return self.client.patch(path, headers=self.h(username), json=json)

    def put(self, username: str, path: str, json: object = None):  # noqa: ANN201
        return self.client.put(path, headers=self.h(username), json=json)


@pytest.fixture()
def api(client) -> Api:  # noqa: ANN001
    return Api(client)


def unique(prefix: str) -> str:
    return f"{prefix} {uuid.uuid4().hex[:8].upper()}"
