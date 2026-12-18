#!/usr/bin/env bash
# Waits for the database, applies migrations, optionally loads the fictional demo data, then starts the server.
set -euo pipefail

echo "Waiting for the database ..."
python - <<'PY'
import sys, time
from sqlalchemy import create_engine, text
from app.core.config import get_settings
engine = create_engine(get_settings().database_url, pool_pre_ping=True)
for attempt in range(60):
    try:
        with engine.connect() as c:
            c.execute(text("SELECT 1"))
        sys.exit(0)
    except Exception:
        time.sleep(2)
sys.exit("Database did not become available")
PY

echo "Applying migrations ..."
alembic upgrade head

if [ "${SEED_DEMO:-false}" = "true" ]; then
  if [ "${ENVIRONMENT:-development}" = "production" ]; then
    echo "SEED_DEMO is ignored in production." >&2
  else
    python -m app.seed demo
  fi
fi

if [ "$(python -m app.seed status)" = "empty" ]; then
  echo "The database is empty. Initialise it with: python -m app.seed bootstrap --email <admin email>" >&2
fi

exec "$@"
