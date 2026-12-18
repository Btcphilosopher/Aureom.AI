"""Backup and restore: pg_dump the test database and restore it into a scratch database."""
import shutil
import subprocess
import uuid

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings

pytestmark = pytest.mark.skipif(not shutil.which("pg_dump") or not shutil.which("pg_restore"),
                                reason="PostgreSQL client tools not installed")


def _libpq(url):
    u = make_url(url)
    return f"postgresql://{u.username}:{u.password}@{u.host}:{u.port or 5432}/{u.database}"


def test_backup_and_restore_round_trip(engine, tmp_path):
    src = get_settings().database_url
    dump = tmp_path / "backup.dump"
    subprocess.run(["pg_dump", "--format=custom", "--no-owner", f"--file={dump}", _libpq(src)], check=True)
    assert dump.stat().st_size > 0
    scratch = f"pcl_restore_{uuid.uuid4().hex[:8]}"
    admin = create_engine(src, isolation_level="AUTOCOMMIT")
    with admin.connect() as c:
        c.execute(text(f'CREATE DATABASE "{scratch}"'))
    target = make_url(src).set(database=scratch)
    try:
        subprocess.run(["pg_restore", "--no-owner", "--exit-on-error", f"--dbname={_libpq(target)}", str(dump)],
                       check=True)
        restored = create_engine(target)
        tables = ["students", "enrolments", "class_memberships", "attendance_records", "audit_logs"]
        with engine.connect() as a, restored.connect() as b:
            for t in tables:
                assert a.execute(text(f"SELECT count(*) FROM {t}")).scalar() == \
                       b.execute(text(f"SELECT count(*) FROM {t}")).scalar(), t
            # Integrity rules survive the restore.
            triggers = {r[0] for r in b.execute(text("SELECT tgname FROM pg_trigger WHERE NOT tgisinternal"))}
            assert {"trg_child_id_immutable", "trg_audit_append_only"} <= triggers
        from sqlalchemy.orm import Session

        from app.services import audit
        with Session(restored) as s:
            assert audit.verify_chain(s)["valid"] is True
        restored.dispose()
    finally:
        with admin.connect() as c:
            c.execute(text(f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)'))
        admin.dispose()
