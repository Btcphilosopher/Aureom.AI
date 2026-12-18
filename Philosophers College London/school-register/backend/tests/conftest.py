"""Test fixtures.

Tests run against a real PostgreSQL database (TEST_DATABASE_URL, default school_register_test)
because the guarantees under test (partial unique indexes, triggers, row locks) are PostgreSQL
features. The schema is built with the Alembic migration, a small version of the fictional demo
data is loaded once, and every test runs inside a transaction that is rolled back afterwards.
"""
from __future__ import annotations

import os
import tempfile

os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://pcl:pcl@localhost:5432/school_register_test"
)
os.environ.setdefault("DOCUMENT_STORAGE_PATH", tempfile.mkdtemp(prefix="pcl-test-docs-"))
os.environ.setdefault("SECRET_KEY", "test-secret-key-not-for-production-use-0123456789")

from collections.abc import Iterator  # noqa: E402
from pathlib import Path  # noqa: E402

import pytest  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, select, text  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

from alembic import command  # noqa: E402
from app import models as m  # noqa: E402
from app.core.config import get_settings  # noqa: E402
from app.core.db import get_db  # noqa: E402
from app.main import app  # noqa: E402
from app.security.access import build_principal  # noqa: E402
from app.seed import demo  # noqa: E402

BACKEND = Path(__file__).resolve().parents[1]
PASSWORD = demo.DEMO_PASSWORD
EMAILS = {
    "admin": "admin@pcl-demo.example",
    "network": "network.admin@pcl-demo.example",
    "head_ngp": "head@ngp.pcl-demo.example",
    "reg_ngp": "registrar@ngp.pcl-demo.example",
    "reg_rsp": "registrar@rsp.pcl-demo.example",
    "reg_pca": "registrar@pca.pcl-demo.example",
    "teacher_ngp": "teacher@ngp.pcl-demo.example",
    "head_pca": "head@pca.pcl-demo.example",
    "senco_ngp": "senco@ngp.pcl-demo.example",
    "dsl_ngp": "dsl@ngp.pcl-demo.example",
    "dpo": "dpo@pcl-demo.example",
    "auditor": "auditor@pcl-demo.example",
}


@pytest.fixture(scope="session")
def engine():
    url = get_settings().database_url
    eng = create_engine(url)
    with eng.begin() as c:
        c.execute(text("DROP SCHEMA IF EXISTS public CASCADE; CREATE SCHEMA public;"))
    cfg = Config(str(BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(BACKEND / "alembic"))
    command.upgrade(cfg, "head")
    with Session(eng, expire_on_commit=False) as s:
        demo.seed(s, verbose=False, small=True)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine) -> Iterator[Session]:
    conn = engine.connect()
    trans = conn.begin()
    session = Session(bind=conn, join_transaction_mode="create_savepoint", expire_on_commit=False)

    def _override():
        yield session

    app.dependency_overrides[get_db] = _override
    try:
        yield session
    finally:
        app.dependency_overrides.pop(get_db, None)
        session.close()
        trans.rollback()
        conn.close()


@pytest.fixture()
def client(db) -> TestClient:
    return TestClient(app)


def login(client: TestClient, who: str) -> dict[str, str]:
    r = client.post("/api/auth/login", json={"email": EMAILS.get(who, who), "password": PASSWORD})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture()
def as_user(client):
    cache: dict[str, dict[str, str]] = {}

    def _get(who: str) -> dict[str, str]:
        if who not in cache:
            cache[who] = login(client, who)
        return cache[who]

    return _get


@pytest.fixture()
def principal(db):
    def _get(who: str = "admin"):
        user = db.scalar(select(m.User).where(m.User.email == EMAILS.get(who, who)))
        return build_principal(db, user)

    return _get


class Ref:
    """Convenience lookups into the seeded demo data."""

    def __init__(self, db: Session):
        self.db = db

    def inst(self, code: str) -> m.Institution:
        return self.db.scalar(select(m.Institution).where(m.Institution.code == code))

    def year(self, code: str) -> m.AcademicYear:
        return self.db.scalar(select(m.AcademicYear).where(
            m.AcademicYear.institution_id == self.inst(code).id, m.AcademicYear.status == "CURRENT"))

    def yg(self, code: str, yg: str) -> m.YearGroup:
        return self.db.scalar(select(m.YearGroup).where(
            m.YearGroup.institution_id == self.inst(code).id, m.YearGroup.code == yg))

    def cls(self, code: str, yg: str, name: str) -> m.SchoolClass:
        return self.db.scalar(select(m.SchoolClass).where(
            m.SchoolClass.academic_year_id == self.year(code).id,
            m.SchoolClass.year_group_id == self.yg(code, yg).id, m.SchoolClass.name == name))

    def student(self, child_id: str) -> m.Student:
        return self.db.scalar(select(m.Student).where(m.Student.child_id == child_id))

    def by_name(self, first: str, surname: str) -> m.Student:
        return self.db.scalar(select(m.Student).where(m.Student.legal_first_name == first,
                                                      m.Student.legal_surname == surname))

    def pupils_in(self, school_class: m.SchoolClass) -> list[m.ClassMembership]:
        return self.db.scalars(select(m.ClassMembership).where(
            m.ClassMembership.class_id == school_class.id, m.ClassMembership.status == "ACTIVE")).all()

    def subject(self, code: str, scode: str) -> m.AcademicSubject:
        return self.db.scalar(select(m.AcademicSubject).where(
            m.AcademicSubject.institution_id == self.inst(code).id, m.AcademicSubject.code == scode))

    def amara(self) -> m.Student:
        return self.by_name("Amara", "Lindqvist")

    def theo(self) -> m.Student:
        return self.by_name("Theo", "Abernathy")


@pytest.fixture()
def ref(db) -> Ref:
    return Ref(db)
