#!/bin/bash
# Restores a backup into a NEW database and never touches an existing one. The caller then verifies the ledger.
# Runs as the database administrator (PGHOST PGUSER PGPASSWORD); the roles bp_owner and bp_app have to exist.
#   restore.sh <backup.dump.cms> <private key> <new database name>
set -euo pipefail
file=$1 key=$2 database=$3
(cd "$(dirname "$file")" && sha256sum --check --quiet "$(basename "$file").sha256")
if [ -n "$(psql -X -At -d postgres -v name="$database" <<< "SELECT 1 FROM pg_database WHERE datname = :'name'")" ]; then
  echo "the database $database already exists" >&2; exit 1
fi
createdb --owner=bp_owner "$database"
openssl cms -decrypt -inform DER -in "$file" -inkey "$key" -binary | pg_restore --dbname="$database" --exit-on-error --single-transaction
psql -X -q -d postgres -v name="$database" <<< "REVOKE CONNECT ON DATABASE :\"name\" FROM PUBLIC; GRANT CONNECT ON DATABASE :\"name\" TO bp_app;"
echo "restored $database; now run: ledger-engine verify"
