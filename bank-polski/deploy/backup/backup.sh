#!/bin/bash
# Consistent backup of the whole database, encrypted for a public key: whoever takes backups cannot read them.
#   PGHOST PGUSER PGPASSWORD PGDATABASE   the database (bp_owner)
#   BACKUP_CERTIFICATE                    X.509 certificate; its private key is kept offline
#   BACKUP_DIR                            target, normally a mounted bucket with object lock
#   BACKUP_KEEP_DAYS                      default 35
# This complements continuous WAL archiving, it does not replace it: see docs/DISASTER-RECOVERY.md.
set -euo pipefail
umask 077
: "${BACKUP_CERTIFICATE:?}" "${BACKUP_DIR:?}"
name="bankpolski-$(date -u +%Y%m%dT%H%M%SZ).dump.cms"
trap 'rm -f "$BACKUP_DIR/$name.part"' EXIT
pg_dump --format=custom --compress=6 | openssl cms -encrypt -aes-256-cbc -binary -stream -outform DER -out "$BACKUP_DIR/$name.part" "$BACKUP_CERTIFICATE"
mv "$BACKUP_DIR/$name.part" "$BACKUP_DIR/$name"
(cd "$BACKUP_DIR" && sha256sum "$name" > "$name.sha256")
find "$BACKUP_DIR" -maxdepth 1 -name 'bankpolski-*.dump.cms*' -mtime "+${BACKUP_KEEP_DAYS:-35}" -delete
echo "$BACKUP_DIR/$name"
