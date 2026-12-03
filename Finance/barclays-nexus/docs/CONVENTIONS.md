# Barclays Nexus — Engineering Conventions

## Repository layout

```
barclays-nexus/
├── backend/
│   ├── nexus/
│   │   ├── core/          config, db, clock, ids, errors, crypto, request context — no domain logic
│   │   ├── platform/      kernel services every module uses: iam, audit, workflow, events,
│   │   │                  notifications, refdata, search, navigation, bootstrap
│   │   ├── modules/       business modules (crm, deal, dashboard, … later: product, pricing, legal …)
│   │   ├── seed/          synthetic development data
│   │   ├── main.py        composition root (the only place modules are wired together)
│   │   ├── realtime.py    WebSocket hub
│   │   └── cli.py         operational commands
│   ├── migrations/        Alembic (one schema per module)
│   └── tests/{unit,integration}
├── frontend/              Next.js app
├── docs/                  architecture, plan, conventions, security, API
└── docker-compose.yml
```

## Module rules

* Layout per module: `models.py`, `schemas.py`, `service.py`, `router.py`, optional `policy.py`, `lifecycle.py`.
* **Routers are thin**: authenticate, check the endpoint permission with `require(...)`, call one service function,
  render the response. No business rules in routers.
* **Services own the rules** and take an explicit `Actor`. They never trust that the router checked data scope.
* Cross-module calls go through the other module's `service` (or its `policy` for visibility). Never write
  another module's tables. Kernel (`core`, `platform`) never imports `modules` — enforced by
  `tests/unit/test_architecture.py`.
* Kernel services stay generic via registration hooks (`workflow.register_decision_hook`, `search.register`,
  `lifecycle.register_guard`). The composition root (`main.py`) performs registration.

## Write path (every state change)

1. Lock the aggregate row (`SELECT … FOR UPDATE`) and check `row_version` (optimistic concurrency, HTTP 409 `STALE_VERSION`).
2. Validate (guards, permissions, SoD). Failures raise a `NexusError` subclass; denials call `audit.record_failure`.
3. Mutate; bump `row_version` (and the economic `version` if economics changed).
4. Append the business event (`deal.transaction_event`).
5. Side effects: approvals, notifications.
6. `events.publish(...)` (outbox).
7. `audit.record(...)` **last** (takes the chain lock).

All in one database transaction, committed by the request dependency.

## Data

* **Money**: `Decimal` in Python, `NUMERIC(28,6)` in Postgres, **strings** in JSON. Never `float`.
* **Time**: timezone-aware UTC (`timestamptz`) from `nexus.core.clock.now()` — never `datetime.now()` directly,
  so the seed and tests can freeze time. Business dates are `date`.
* **Identifiers**: UUID primary keys; human references from sequences via `nexus.core.ids`
  (`CLI-`, `NTX-YYYY-`, `APR-`). Expose references in URLs and UI.
* **Enumerations**: upper-case strings with DB `CHECK` constraints; Python `StrEnum` where code branches on them.
* **Synthetic data** carries `is_synthetic = true` and/or `source = 'SYNTHETIC'`.

## API

* Prefix `/api/v1`. Resources by human reference: `/transactions/NTX-2026-000042`.
* Errors: RFC 7807 `application/problem+json` with stable `code` (`PERMISSION_DENIED`, `GUARD_FAILED`,
  `STALE_VERSION`, `SEGREGATION_OF_DUTIES`, `VALIDATION_FAILED`, …) and `request_id`. Guard failures include
  `blockers: [str]`.
* Writes that depend on prior state require `expected_row_version`.
* PATCH sends only changed fields; services receive `model_dump(exclude_unset=True)`, so an omitted field is
  unchanged and an explicit `null` clears it (rejected with `REQUIRED_FIELD` for NOT NULL columns).
* Lists return `{items, total, page, page_size}`.
* Restricted or out-of-scope records return **404**, not 403, so existence is not disclosed.

## Testing

* `tests/unit` — pure logic, no database (rules, policies' pure parts, hashing, security primitives, architecture).
* `tests/integration` — real PostgreSQL via the HTTP API (`TestClient`), rebuilt from migrations per session and
  seeded through the service layer. Tests create uniquely named records; never assume an empty database.
* Every control gets a negative test: denied permission, blocked guard, SoD violation, stale version, tampering.
* Run: `make test` (needs Postgres) or `make test-unit`.

## Style

* Python 3.12+, type hints everywhere, `from __future__ import annotations`.
* Line length 120. Docstrings explain *why* and the invariants, not what the code literally does.
* TypeScript strict mode; server types mirrored in `frontend/lib/types.ts`.
* Commit messages: imperative subject, body explains intent and verification.
