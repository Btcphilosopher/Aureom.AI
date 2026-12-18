#!/usr/bin/env bash
# Back up the School Register: a pg_dump of the database plus an archive of the (already encrypted)
# document store.
#
#   DATABASE_URL=postgresql://user:pass@host:5432/school_register \
#   DOCUMENT_STORAGE_PATH=/data/documents BACKUP_DIR=/backups scripts/backup.sh
#
# Encryption keys are NOT included: keep DATA_ENCRYPTION_KEY in your secrets manager. A backup
# without the key cannot be used to read documents or encrypted fields.
#
# Pruning: when BACKUP_RETENTION_DAYS is set, files in BACKUP_DIR (top level only) whose names
# start with "school-register-" and are older than that many days are removed. Nothing else is touched.
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL is required}"
: "${BACKUP_DIR:?BACKUP_DIR is required}"
DB_URL="${DATABASE_URL/+psycopg/}"   # accept the SQLAlchemy form too
STAMP="$(date -u +%Y%m%dT%H%M%SZ)"

mkdir -p "$BACKUP_DIR"
umask 077

DUMP="$BACKUP_DIR/school-register-$STAMP.dump"
pg_dump --format=custom --no-owner --file="$DUMP.partial" "$DB_URL"
mv "$DUMP.partial" "$DUMP"
(cd "$BACKUP_DIR" && sha256sum "$(basename "$DUMP")" > "$(basename "$DUMP").sha256")
echo "Database backup: $DUMP ($(du -h "$DUMP" | cut -f1))"

if [ -n "${DOCUMENT_STORAGE_PATH:-}" ] && [ -d "$DOCUMENT_STORAGE_PATH" ]; then
  DOCS="$BACKUP_DIR/school-register-documents-$STAMP.tar.gz"
  tar -czf "$DOCS" -C "$DOCUMENT_STORAGE_PATH" .
  (cd "$BACKUP_DIR" && sha256sum "$(basename "$DOCS")" > "$(basename "$DOCS").sha256")
  echo "Document backup: $DOCS"
fi

if [ -n "${BACKUP_RETENTION_DAYS:-}" ] && [ -d "$BACKUP_DIR" ]; then
  find "$BACKUP_DIR" -maxdepth 1 -type f -name 'school-register-*' -mtime "+$BACKUP_RETENTION_DAYS" -print -delete
fi
