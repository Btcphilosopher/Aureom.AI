#!/bin/bash
# Runs once, when the database is created. bp_owner owns the schema and applies migrations; the services use bp_app,
# which can neither change the schema nor write to the ledger directly.
set -euo pipefail
psql -v ON_ERROR_STOP=1 -v owner="$BP_OWNER_PASSWORD" -v app="$BP_APP_PASSWORD" --username "$POSTGRES_USER" --dbname postgres <<'SQL'
CREATE ROLE bp_owner LOGIN CREATEROLE PASSWORD :'owner';
CREATE ROLE bp_app LOGIN PASSWORD :'app';
CREATE DATABASE bankpolski OWNER bp_owner;
REVOKE CONNECT ON DATABASE bankpolski FROM PUBLIC;
GRANT CONNECT ON DATABASE bankpolski TO bp_app;
SQL
