#!/usr/bin/env bash
# Recreate the database schema and load the fictional demo data. DESTROYS ALL DATA in DATABASE_URL.
set -euo pipefail
cd "$(dirname "$0")/.."
python - <<'PY'
from sqlalchemy import create_engine, text
from app.core.config import get_settings
url = get_settings().database_url
if "localhost" not in url and "@db" not in url and "127.0.0.1" not in url:
    raise SystemExit("Refusing to reset a non-local database")
eng = create_engine(url)
with eng.begin() as c:
    c.execute(text("DROP SCHEMA public CASCADE; CREATE SCHEMA public;"))
PY
alembic upgrade head
python -m app.seed demo
