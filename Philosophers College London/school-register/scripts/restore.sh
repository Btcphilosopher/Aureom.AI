#!/usr/bin/env bash
# Restore a School Register backup made by backup.sh into an EMPTY database, then check it.
#
#   DATABASE_URL=postgresql://user:pass@host:5432/school_register_restored \
#   scripts/restore.sh backups/school-register-20261218T020000Z.dump [documents.tar.gz]
#
# Restoring over a live register is deliberately not supported: restore into a new database,
# check it, then repoint the application. The integrity triggers and the audit hash chain are
# part of the dump and are checked after the restore.
set -euo pipefail

DUMP="${1:?usage: restore.sh <backup.dump> [documents.tar.gz]}"
DOCS="${2:-}"
: "${DATABASE_URL:?DATABASE_URL is required}"
DB_URL="${DATABASE_URL/+psycopg/}"

if [ -f "$DUMP.sha256" ]; then
  (cd "$(dirname "$DUMP")" && sha256sum --check --quiet "$(basename "$DUMP").sha256")
  echo "Checksum verified."
fi

TABLES="$(psql "$DB_URL" -Atc "SELECT count(*) FROM information_schema.tables WHERE table_schema = 'public'")"
if [ "$TABLES" != "0" ]; then
  echo "Target database is not empty ($TABLES tables). Restore into a new, empty database." >&2
  exit 1
fi

pg_restore --no-owner --exit-on-error --dbname="$DB_URL" "$DUMP"
echo "Database restored."

if [ -n "$DOCS" ]; then
  : "${DOCUMENT_STORAGE_PATH:?DOCUMENT_STORAGE_PATH is required to restore documents}"
  mkdir -p "$DOCUMENT_STORAGE_PATH"
  tar -xzf "$DOCS" -C "$DOCUMENT_STORAGE_PATH"
  echo "Documents restored to $DOCUMENT_STORAGE_PATH."
fi

psql "$DB_URL" -Atc "SELECT 'students: ' || count(*) FROM students"
psql "$DB_URL" -Atc "SELECT 'audit entries: ' || count(*) FROM audit_logs"
TRIGGERS="$(psql "$DB_URL" -Atc "SELECT count(*) FROM pg_trigger WHERE tgname IN ('trg_child_id_immutable','trg_audit_append_only')")"
[ "$TRIGGERS" = "2" ] || { echo "Integrity triggers missing after restore" >&2; exit 1; }
echo "Integrity triggers present."

# Verify the audit hash chain when the application code is available alongside this script.
BACKEND="$(cd "$(dirname "$0")/../backend" 2>/dev/null && pwd || true)"
if [ -n "$BACKEND" ] && [ -f "$BACKEND/app/services/audit.py" ]; then
  (cd "$BACKEND" && DATABASE_URL="$DATABASE_URL" python3 - <<'PY'
import sys
from app.core.db import SessionLocal
from app.services import audit
with SessionLocal() as s:
    result = audit.verify_chain(s)
print("Audit chain:", "valid" if result["valid"] else f"BROKEN {result}")
sys.exit(0 if result["valid"] else 1)
PY
  ) || { echo "Audit chain verification failed or could not run." >&2; exit 1; }
fi
