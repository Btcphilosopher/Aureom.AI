"""Operational commands.

    python -m nexus.cli bootstrap      # sync role catalogue, currencies, desks (every environment)
    python -m nexus.cli seed           # synthetic development dataset (development/test only)
    python -m nexus.cli verify-audit   # verify the audit hash chain
    python -m nexus.cli export-openapi PATH
"""

from __future__ import annotations

import argparse
import json
import sys

from nexus.core.db import session_factory


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="nexus")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bootstrap")
    sub.add_parser("seed")
    sub.add_parser("verify-audit")
    export = sub.add_parser("export-openapi")
    export.add_argument("path")
    args = parser.parse_args(argv)

    if args.command == "export-openapi":
        from nexus.main import app

        with open(args.path, "w") as fh:
            json.dump(app.openapi(), fh, indent=2, sort_keys=False)
            fh.write("\n")
        print(f"OpenAPI written to {args.path}")
        return 0

    with session_factory()() as db:
        if args.command == "bootstrap":
            from nexus.platform import bootstrap

            print(json.dumps(bootstrap.run(db)))
            db.commit()
        elif args.command == "seed":
            from nexus.seed import synthetic

            summary = synthetic.run(db)
            print(json.dumps(summary.__dict__))
        elif args.command == "verify-audit":
            from nexus.platform.audit import service as audit

            result = audit.verify_chain(db)
            print(json.dumps({**result.__dict__, "verified_at": result.verified_at.isoformat()}))
            return 0 if result.valid else 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
