"""Command line: python -m app.seed demo | bootstrap --email ... --password ..."""
from __future__ import annotations

import argparse
import getpass
import sys
import time

from app.core.db import SessionLocal
from app.security.passwords import password_problems
from app.seed import demo


def main() -> int:
    parser = argparse.ArgumentParser(prog="python -m app.seed")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("demo", help="Load fictional demonstration data into an empty database")
    boot = sub.add_parser("bootstrap", help="Production initialisation: roles, permissions and one administrator")
    boot.add_argument("--email", required=True)
    boot.add_argument("--name", default="System Administrator")
    boot.add_argument("--password", help="Prompted for if omitted")
    sub.add_parser("status", help="Report whether the database has been initialised")
    args = parser.parse_args()

    with SessionLocal() as db:
        if args.command == "status":
            print("initialised" if demo.already_seeded(db) else "empty")
            return 0
        if demo.already_seeded(db):
            print("Database already initialised; nothing to do.")
            return 0
        if args.command == "demo":
            print("Loading FICTIONAL demonstration data ...")
            t = time.time()
            summary = demo.seed(db)
            print(f"Done in {time.time() - t:.1f}s: {summary}")
            print(f"Demo accounts use the password: {demo.DEMO_PASSWORD}")
            return 0
        password = args.password or getpass.getpass("Administrator password: ")
        problems = password_problems(password)
        if problems:
            print("Password rejected: " + "; ".join(problems), file=sys.stderr)
            return 2
        demo.seed_reference_only(db, args.email, password, args.name)
        print(f"Initialised. Administrator: {args.email}")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
