"""Operations command line: bankpolski <command>."""
import argparse
import json
import logging
import os
from datetime import date

import psycopg

from .shared.config import settings
from .shared.db import close_pool, dumps, migrate, transaction

SCHEMAS = ["iam", "org", "audit", "crm", "core", "payments", "lending", "corporate", "treasury", "fx", "invest", "risk", "compliance", "accounting", "reporting"]


def reset(url: str | None = None):
    if settings().is_production:
        raise SystemExit("reset is not available in production")
    with psycopg.connect(url or settings().owner_database_url, autocommit=True) as c:
        for s in SCHEMAS:
            c.execute(f"DROP SCHEMA IF EXISTS {s} CASCADE")
        c.execute("DROP TABLE IF EXISTS public.schema_migrations")
    migrate(url)


def bootstrap(business_date: date):
    """First start of an empty installation: system user, business date, and two people so that access changes can already be approved."""
    from .services.accounting.service import ensure_period
    from .services.identity import service as identity
    with transaction(service="bootstrap") as db:
        if db.val("SELECT 1 FROM core.system_state"):
            raise SystemExit("already initialised")
        db.exec("INSERT INTO core.system_state(business_date) VALUES (%s)", (business_date,))
        ensure_period(db, business_date)
        s = identity.create_user(db, "system", "System", "SYSTEM", None)
        identity.assign_roles(db, s["id"], ["SYSTEM"])
        for username, role in (("access.admin", "IT_ADMIN"), ("security.officer", "SECURITY_OFFICER")):
            u = identity.create_user(db, username, username, "STAFF", None)
            identity.assign_roles(db, u["id"], [role])
            print(f"{username}: {u['initial_password']}  (an authenticator is enrolled at first sign-in)")


def main():
    p = argparse.ArgumentParser(prog="bankpolski", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("migrate", help="apply database migrations")
    sub.add_parser("reset", help="development: drop everything and migrate again")
    s = sub.add_parser("seed", help="development: create synthetic data")
    s.add_argument("--profile", choices=["demo", "test"], default="demo")
    s.add_argument("--end", type=date.fromisoformat, default=None, help="last business day of the generated history")
    s.add_argument("--if-empty", action="store_true", help="do nothing when the database already holds data")
    b = sub.add_parser("bootstrap", help="initialise an empty installation")
    b.add_argument("--date", type=date.fromisoformat, default=date.today())
    sub.add_parser("eod", help="close the business day and open the next one")
    sub.add_parser("check", help="verify the consistency of the ledger")
    sub.add_parser("openapi", help="print the API description")
    sub.add_parser("worker", help="run the background worker")
    r = sub.add_parser("serve", help="run the API")
    r.add_argument("--host", default="127.0.0.1")
    r.add_argument("--port", type=int, default=8000)
    r.add_argument("--workers", type=int, default=1, help="number of processes")
    a = p.parse_args()
    logging.basicConfig(level=os.environ.get("BP_LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    if a.command == "migrate":
        print("applied:", ", ".join(migrate()) or "nothing to do")
    elif a.command == "reset":
        reset()
    elif a.command == "seed":
        from .seed import PASSWORD, seed
        if a.if_empty:
            with transaction() as db:
                if db.val("SELECT 1 FROM core.system_state"):
                    raise SystemExit(0)
        seed(a.profile, a.end)
        print(f"Synthetic users are ready. Password: {PASSWORD}")
    elif a.command == "bootstrap":
        bootstrap(a.date)
    elif a.command == "eod":
        from .services.core import eod
        from .worker import system_user
        print(dumps(eod.run(system_user())))
    elif a.command == "check":
        from .services.core.router import check_integrity
        with transaction(readonly=True) as db:
            result = check_integrity(db)
        print(json.dumps(json.loads(dumps(result)), indent=2, ensure_ascii=False))
        raise SystemExit(0 if result["ok"] else 1)
    elif a.command == "openapi":
        from .app import app
        print(json.dumps(app.openapi(), ensure_ascii=False))
    elif a.command == "worker":
        from .worker import main as work
        work()
    elif a.command == "serve":
        import uvicorn
        uvicorn.run("bankpolski.app:app", host=a.host, port=a.port, workers=a.workers, log_level="warning")
    close_pool()


if __name__ == "__main__":
    main()
