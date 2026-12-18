# Philosopher's College London — School Register

**One Child. One Permanent Identity. One Continuous Educational Record.**

A universal school register, student information system and permanent Child ID platform for a
network of schools, nurseries, academies and colleges. Every child receives one permanent Child ID
(for example `PCL-00000017`) the first time they are registered. That ID follows them through every
academic year, class, transfer and school until they leave and join the alumni register. It is
never reissued, changed or derived from personal details.

> **Demonstration data.** The demo data set is entirely fictional: every child, family, member of
> staff and school is invented, and the interface shows a "Demonstration environment" banner
> while demo mode is on. Never load real children's data into a demo deployment.

## What's in it

| Area | Highlights |
|---|---|
| Child ID engine | Configurable format, sequential allocation under a row lock, database triggers that make a Child ID immutable, QR code, retired IDs after a merge resolve to the surviving record |
| Identity | Identity kept separate from enrolment, name/identity history, duplicate scoring, a human reconciliation queue — the system never merges on its own |
| School register | Twelve register views, server-side search/filter/sort/paging, CSV/XLSX/PDF export with a stated purpose |
| Records | Educational journey timeline (append-only), academic years with progression runs, AM/PM attendance with configurable codes, assessments, examinations, reports, achievements |
| Workflows | 12-step admissions with bulk CSV/XLSX import and duplicate review, 10-step transfers with secure packages for schools outside the network, leaving and alumni |
| Sensitive records | Support and safeguarding-administrative records and contact restrictions under separate permissions, encrypted at rest |
| Governance | Role-based, scope-aware access; MFA; hash-chained, append-only audit log; data subject requests; retention schedule; access reviews |
| Reporting | Dashboard, attendance and population analytics, anonymised aggregates with small-number suppression |
| Assistant | Optional, read-only administrative assistant that finds, summarises and flags. It refuses identity changes, admissions, safeguarding determinations, diagnosis, grade changes, transfer approval and deletion |

## Quick start (Docker)

```bash
cp .env.example .env        # edit the passwords and keys
docker compose up --build
```

Open <http://localhost:8080>. With `SEED_DEMO=true` the fictional demo data loads on first start
(about a minute). Sign in as `admin@pcl-demo.example` with password `Demo-Register-2026`; the
sign-in page lists the other demo roles. API documentation is at <http://localhost:8080/api/docs>.

For local development without Docker, production deployment and configuration, see
[docs/INSTALLATION.md](docs/INSTALLATION.md).

## Repository layout

```
backend/     FastAPI + SQLAlchemy + Alembic API, demo seeder, pytest suite
frontend/    React + TypeScript + Vite + Tailwind web client, vitest unit tests
e2e/         Playwright end-to-end tests against a running stack
analytics/   Export of anonymised aggregate statistics
scripts/     Backup and restore
deploy/      Backup sidecar used by docker-compose
docs/        Installation, administration, API, architecture, security, data protection, assistant
```

## Tests

```bash
cd backend && python -m pytest -q          # 76 tests on PostgreSQL (TEST_DATABASE_URL)
cd frontend && npm run typecheck && npm test
cd e2e && npm install && npx playwright test --trace off   # needs the API and web client running
```

The backend suite covers Child ID uniqueness and immutability, duplicate detection and
reconciliation, progression, transfers, history preservation, attendance, RBAC, audit chain
integrity, exports, and a pg_dump/pg_restore round trip. CI runs all three suites plus a Docker
build ([.github/workflows/school-register.yml](../../.github/workflows/school-register.yml)).

## Documentation

- [Installation and configuration](docs/INSTALLATION.md)
- [Administrator guide](docs/ADMIN_GUIDE.md)
- [API guide](docs/API.md)
- [Architecture](docs/ARCHITECTURE.md)
- [Security](docs/SECURITY.md)
- [Data protection, retention and breach procedure](docs/DATA_PROTECTION.md)
- [Administrative assistant](docs/AI_ASSISTANT.md)
