"""Command line: migrate, seed and serve. The database is DATABASE_URL, or a local SQLite file."""

from __future__ import annotations

import argparse
import os
import sys

from @{pkg}.database import Database, MigrationError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="@{dist}", description="@{title}")
    parser.add_argument("--database", default=os.environ.get("DATABASE_URL", "sqlite:///@{pkg}.db"))
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("migrate", help="create or update the tables")
    commands.add_parser("seed", help="add a few invented rows to empty tables")
    serve = commands.add_parser("serve", help="serve the HTTP API")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8200)
    options = parser.parse_args(argv)
    try:
        database = Database(options.database)
        applied = database.migrate()
    except (ValueError, MigrationError) as exc:
        print(f"@{dist}: {exc}", file=sys.stderr)
        return 1
    print(f"Applied {', '.join(applied)}" if applied else "The database is up to date.")
    if options.command == "seed":
        from @{pkg}.seed import seed

        print(f"{sum(seed(database).values())} rows created")
    elif options.command == "serve":
        import uvicorn

        from @{pkg}.api import create_app

        uvicorn.run(create_app(database), host=options.host, port=options.port)
    return 0


if __name__ == "__main__":
    sys.exit(main())
