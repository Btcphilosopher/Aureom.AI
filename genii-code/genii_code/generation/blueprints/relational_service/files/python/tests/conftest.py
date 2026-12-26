"""Every test that uses `database` runs on SQLite and on PostgreSQL.

PostgreSQL is taken from TEST_DATABASE_URL, or started as a temporary cluster when its programs are
installed. When neither is possible the PostgreSQL half is reported as skipped, not as passed.
"""

import os
import shutil
import subprocess
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from psycopg import sql

from @{pkg}.database import Database


@pytest.fixture(scope="session")
def postgres(tmp_path_factory):
    if url := os.environ.get("TEST_DATABASE_URL"):
        yield url
        return
    folder = next((p for p in sorted(Path("/usr/lib/postgresql").glob("*/bin"), reverse=True) if (p / "initdb").exists()), None)
    if folder is None and shutil.which("initdb"):
        folder = Path(shutil.which("initdb")).parent
    if folder is None:
        pytest.skip("PostgreSQL is not installed and TEST_DATABASE_URL is not set")
    if os.geteuid() == 0:
        pytest.skip("PostgreSQL refuses to run as root; set TEST_DATABASE_URL or run as another user")
    data = tmp_path_factory.mktemp("postgres")
    subprocess.run([folder / "initdb", "-D", data / "db", "-U", "test", "--auth=trust", "--no-sync"], check=True, capture_output=True)
    options = f"-k {data} -c listen_addresses='' -c fsync=off"
    subprocess.run([folder / "pg_ctl", "-D", data / "db", "-o", options, "-w", "-l", data / "log", "start"], check=True, capture_output=True)
    try:
        yield f"postgresql://test@/postgres?host={data}"
    finally:
        subprocess.run([folder / "pg_ctl", "-D", data / "db", "-m", "immediate", "stop"], check=False, capture_output=True)


@pytest.fixture(params=["sqlite", "postgresql"])
def empty_database(request, tmp_path):
    if request.param == "sqlite":
        yield Database(f"sqlite:///{tmp_path / 'test.db'}")
        return
    url, name = request.getfixturevalue("postgres"), f"test_{uuid4().hex[:12]}"
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
    parts = psycopg.conninfo.conninfo_to_dict(url)
    host = parts["host"]
    target = f"postgresql://{parts['user']}@/{name}?host={host}" if host.startswith("/") else url.rsplit("/", 1)[0] + f"/{name}"
    yield Database(target)
    with psycopg.connect(url, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE {} WITH (FORCE)").format(sql.Identifier(name)))


@pytest.fixture
def database(empty_database):
    empty_database.migrate()
    return empty_database
