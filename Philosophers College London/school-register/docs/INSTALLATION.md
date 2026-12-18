# Installation and configuration

## 1. Docker Compose (recommended)

Requirements: Docker with Compose v2.

```bash
cp .env.example .env
docker compose up --build -d
docker compose logs -f backend      # watch migrations and the first-start demo load
```

| Service | Purpose |
|---|---|
| `db` | PostgreSQL 16, data in the `db-data` volume |
| `backend` | API on port 8000 inside the network. On start it waits for the database, runs `alembic upgrade head`, loads the demo data if `SEED_DEMO=true` and the database is empty, then starts uvicorn |
| `frontend` | nginx serving the built web client on `${WEB_PORT:-8080}` and forwarding `/api/` to the backend |
| `backup` | Runs `scripts/backup.sh` at start and every `BACKUP_INTERVAL_HOURS`, writing to `./backups` |

Only the web port is published. The database and API are reachable only on the internal network.

### Starting with an empty register (no demo data)

Set `SEED_DEMO=false`, start the stack, then create the first administrator:

```bash
docker compose exec backend python -m app.seed bootstrap --email admin@your-school.example --name "Full Name"
```

This loads the permission catalogue, roles, attendance codes, the default Child ID scheme and the
retention schedule, and prompts for the administrator's password. Everything else — institutions,
users and academic years — is then created in **Administration**.

## 2. Local development

Requirements: Python 3.12+, Node 22+, PostgreSQL 16.

```bash
createuser -P pcl                       # password: pcl
createdb -O pcl school_register
createdb -O pcl school_register_test

cd backend
python -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt
alembic upgrade head
python -m app.seed demo                 # fictional demo data
uvicorn app.main:app --reload --port 8000

cd ../frontend
npm install
npm run dev                             # http://localhost:5173, proxies /api to :8000
```

`backend/scripts/reset_demo.sh` drops and recreates a local database with fresh demo data. It
refuses to run against a database that isn't on localhost or the compose `db` host.

## 3. Configuration

All settings come from environment variables (or `backend/.env`).

| Variable | Default | Notes |
|---|---|---|
| `DATABASE_URL` | `postgresql+psycopg://pcl:pcl@localhost:5432/school_register` | SQLAlchemy URL |
| `SECRET_KEY` | development value | Signs access tokens. **Required in production**, ≥ 32 random characters |
| `DATA_ENCRYPTION_KEY` | development value | 32 random bytes, base64. AES-256-GCM key for encrypted fields and documents. **Required in production; back it up separately from the database** |
| `ENVIRONMENT` | `development` | `production` enables HSTS and the start-up checks below |
| `DEMO_MODE` | `true` | Shows the demo banner and demo sign-in list |
| `ENFORCE_MFA` | `false` | When true, roles in `MFA_REQUIRED_ROLES` must enrol in MFA before working |
| `MFA_REQUIRED_ROLES` | `SYSTEM_ADMIN,NETWORK_ADMIN,SCHOOL_ADMIN,DSL` | |
| `ACCESS_TOKEN_MINUTES` / `SESSION_IDLE_MINUTES` | 30 / 60 | |
| `MAX_FAILED_LOGINS` / `LOCKOUT_MINUTES` | 5 / 15 | |
| `CORS_ORIGINS` | `http://localhost:5173,http://localhost:8080` | Comma-separated |
| `DOCUMENT_STORAGE_PATH` | `./storage/documents` | Encrypted document files |
| `MAX_UPLOAD_BYTES` | 15 MB | |
| `SMALL_CELL_THRESHOLD` | 3 | Suppression threshold for anonymised statistics |
| `AI_LLM_PROVIDER` | `none` | `anthropic` enables optional drafting help; see [AI_ASSISTANT.md](AI_ASSISTANT.md) |

### Production start-up checks

With `ENVIRONMENT=production` the API **refuses to start** unless all of the following hold:

- `SECRET_KEY` is set and is not the development value.
- `DATA_ENCRYPTION_KEY` is set and is not the development value.
- `DEMO_MODE=false`.
- `ENFORCE_MFA=true`.

`SEED_DEMO` is ignored in production.

Generate keys with:

```bash
python3 -c "import secrets; print(secrets.token_urlsafe(48))"                     # SECRET_KEY
python3 -c "import os, base64; print(base64.b64encode(os.urandom(32)).decode())"  # DATA_ENCRYPTION_KEY
```

Put TLS in front of the web container, for example with a load balancer or a reverse proxy. The
container itself serves plain HTTP on port 8080.

## 4. Backup and restore

```bash
DATABASE_URL=postgresql://pcl:…@host/school_register BACKUP_DIR=/backups \
  DOCUMENT_STORAGE_PATH=/data/documents BACKUP_RETENTION_DAYS=35 scripts/backup.sh
```

This writes a `pg_dump` custom-format file and a tarball of the encrypted document store, each
with a SHA-256 checksum. When `BACKUP_RETENTION_DAYS` is set, backup files in `BACKUP_DIR` older
than that are pruned. Encryption keys are never included in a backup.

To restore, use a **new, empty** database. The script refuses a non-empty target.

```bash
createdb -O pcl school_register_restored
DATABASE_URL=postgresql://pcl:…@host/school_register_restored \
  DOCUMENT_STORAGE_PATH=/data/documents-restored \
  scripts/restore.sh /backups/school-register-<stamp>.dump /backups/school-register-documents-<stamp>.tar.gz
```

The restore script runs these checks:

- It verifies the checksum.
- It confirms the Child ID and audit integrity triggers survived.
- It re-verifies the audit hash chain.

Once the checks pass, point the application at the restored database. Run a restore drill at
least once a term. The automated test `tests/test_backup_restore.py` performs the same round trip
in CI.

## 5. Upgrading

Back up first, then deploy the new images. The backend applies pending Alembic migrations on
start. Migrations never rewrite Child IDs, the journey or the audit log.
