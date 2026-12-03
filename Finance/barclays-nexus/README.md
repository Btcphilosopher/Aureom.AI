# Barclays Nexus

**Global Derivatives, Trading & Transaction Management Platform — an integrated institutional operating system for the
derivative lifecycle:** customer → sales → structuring → pricing → risk → contract → execution → obligations →
settlement → portfolio, all on one auditable Transaction Record.

> **Notice.** "Barclays Nexus" is a working project title. This software is not produced, endorsed or operated by
> Barclays or any other financial institution, and it carries no Barclays logo or trade dress (the product name is
> configurable with `NEXT_PUBLIC_BRAND_NAME`). **All data is synthetic**: clients, people, LEIs (`SYNT…`), trades,
> FX reference rates and every figure on every screen are fictional. The platform does not connect to market data,
> trading venues or payment rails, and nothing in it is investment, legal or regulatory advice.

Status: **Phase 1 (Foundation) of 7** — see [Development status](#development-status) and
[`docs/DEVELOPMENT_PLAN.md`](docs/DEVELOPMENT_PLAN.md).

---

## What Phase 1 delivers

* **Nexus Transaction Record** — one record per deal with a guarded lifecycle
  (ORIGINATION → STRUCTURING ⇄ PRICING → RISK_REVIEW → DOCUMENTATION → EXECUTION → LIVE → MATURED/TERMINATED → CLOSED,
  plus cancellation and rework paths), versioned economic terms, an append-only event history and optimistic locking.
* **Approvals engine** — maker-checker with segregation of duties: approvers can't be the requester or the deal owner,
  one decision per person per terms version, and approvals bound to the exact terms version they cover (amendments
  supersede them).
* **Security** — Argon2id passwords, opaque server-side sessions with idle/absolute expiry, lockout, TOTP MFA,
  CSRF protection, RBAC (40 permissions, 13 roles), ABAC (desk scoping, information barriers), role SoD.
* **Tamper-evident audit** — every action, denial and failure, in a SHA-256 hash chain protected by database
  triggers, with a verification endpoint.
* **Clients** — legal-entity records with LEI validation; KYC and activation reserved to compliance.
* **Executive dashboard** — computed only from records the caller may see; modules not yet built are shown as
  unavailable rather than filled with invented numbers.
* **Platform services** — global search, notifications, transactional outbox, WebSocket live updates (filtered per
  user), role-filtered navigation across all 17 workspaces.
* **Synthetic dataset** — 19 users, 18 clients, 31 deals in every lifecycle stage, 88 approvals and 417 audit events,
  generated deterministically through the service layer.
* **Web application** (Next.js) — sign-in with MFA, role-filtered navigation, executive dashboard, origination board,
  transaction grid and detail (lifecycle actions with their blockers, terms editor, approvals, event history),
  clients with compliance controls, approvals queue with maker-checker decisions, user and role administration,
  audit log with chain verification, global search (Ctrl/⌘K), notifications and live updates. Workspaces from later
  phases open a "not built yet" page and never show sample figures.

## Quick start

### Docker

```bash
cp .env.example .env
```

```bash
docker compose up --build
```

Web: <http://localhost:3000> · API docs: <http://localhost:8000/api/docs>. The `migrate` service applies migrations
and loads the synthetic dataset in development. If PostgreSQL already runs on your machine, set
`POSTGRES_HOST_PORT=5433` in `.env`. The web image fixes the API location and public settings at build time, so
rebuild it (`--build`) after changing `NEXT_PUBLIC_*` values.

### Local (PostgreSQL 16 required)

```bash
make setup
```

```bash
make seed
```

Then run `make api` and `make web` in two terminals. `make help` lists all commands. The defaults expect a database
`nexus` owned by user `nexus` (password `nexus_dev_only`) on `localhost:5432`; override with `NEXUS_DATABASE_URL`.

### Demo accounts

Every synthetic account uses the password `Nexus-Demo-2026!` (development and test only; the seed refuses to run
elsewhere).

| Username | Role | Try |
|----------|------|-----|
| `r.okafor` | Executive | Firm-wide dashboard |
| `j.whitmore` | Relationship manager | Register enquiries, onboard clients |
| `a.novak` | Structurer | Amend terms, submit for review |
| `l.fischer` | Trader (commodities desk) | Desk-scoped view; execute deals |
| `s.reyes` | Risk officer | Decide RISK approvals |
| `h.brandt` | Credit officer | Decide CREDIT approvals |
| `c.adeyemi` | Legal counsel | Decide LEGAL approvals |
| `e.walsh` | Compliance officer | KYC, restricted clients, COMPLIANCE approvals |
| `n.kowalski` | Auditor | Read-only audit trail and chain verification |
| `m.ellis` | System administrator | Users and roles only — no business data |

Others: `p.sharma` (RM), `d.laurent` (sales), `k.tanaka` (quant), `o.mensah`, `f.castillo`, `m.chen`, `b.hartley`,
`i.romano` (traders), `g.moreau` (operations).

## Tests

```bash
make test
```

Runs unit and integration tests. Integration tests use a real PostgreSQL database `nexus_test`, rebuilt from
migrations and reseeded on every run. `make test-unit` runs the database-free tests only.

## Repository map

| Path | Contents |
|------|----------|
| `backend/nexus/core` | Configuration, database, clock, identifiers, errors, crypto, request context |
| `backend/nexus/platform` | Kernel: IAM, audit, workflow (approvals), events, notifications, refdata, search, navigation |
| `backend/nexus/modules` | Business modules: `crm`, `deal`, `dashboard` (later phases add their modules here) |
| `backend/migrations` | Alembic migrations |
| `backend/tests` | Unit and integration tests |
| `frontend/` | Next.js web application |
| `docs/` | Architecture, development plan, conventions, security, API and adapter specifications, OpenAPI |

Read [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) first, then [`docs/CONVENTIONS.md`](docs/CONVENTIONS.md),
[`docs/SECURITY.md`](docs/SECURITY.md) and [`docs/API.md`](docs/API.md).

---

## Development status

### Phase 1 — Foundation (2026-12-03)

**Implemented.** Everything listed under "What Phase 1 delivers", plus Alembic migration `0001_foundation`
(upgrade and downgrade verified), CLI (`bootstrap`, `seed`, `verify-audit`, `export-openapi`), health probes,
RFC 7807 errors, security headers, Docker images and Compose file, and the documentation set.

**Tests and verification.**
* Backend: **58 passed** (stable across repeated runs) — unit tests for permissions, lifecycle rules, security
  primitives, configuration, audit hashing and architecture boundaries; integration tests against PostgreSQL for
  authentication, access control, the platform services, list filters and paging, partial updates and the
  lifecycle. The Phase 1 portion of the mandatory scenario (British Energy Holdings Ltd hedging £500m of energy
  spend) runs end to end in `test_british_energy_holdings_end_to_end`, from enquiry and KYC to execution, maturity,
  closure and audit-chain verification.
* Frontend: production build, ESLint and `tsc --noEmit` clean. Browser checks (Playwright) as several roles: a risk
  officer approves from the transaction page while another user's open page updates live; the dashboard's
  stale-pipeline alert opens the matching list; approvals page; RM picker for non-admins; clearing client fields;
  compliance clearing a review date; SoD refusal when assigning conflicting roles; audit chain verification.
  No console errors or server errors.
* Docker: both images build; `docker compose up` brings up PostgreSQL, runs `migrate` (migrations, role sync,
  synthetic seed), then the API and web app; the browser checks above pass against the containers.

**Unfinished functionality.**
* Workspaces for phases 2–7 (Sales & Origination detail, Product Marketplace, Structuring, Pricing, Trading &
  Execution, Contracts, Obligations, Payments, Collateral, Portfolio, Risk, Compliance, AI, Reporting) appear in
  navigation marked *planned* and show what they will contain; they hold no functionality yet.
* No pricing, valuation, risk measures, contract generation, obligations or settlement, so the dashboard shows those
  panels as unavailable.
* Clients lack UBOs, KYC cases, documents, limits and trading permissions (Phase 2).
* Deal terms are free-form until product templates arrive (Phase 2.3); the UI edits them as name/value pairs
  (non-text values as JSON).
* Wide grids (transactions) scroll horizontally below about 1300px; date inputs follow the browser locale.

**Architectural problems to address.**
* All audited writes take one advisory lock to extend the hash chain. Correct, but it caps write throughput;
  partition the chain (per day or per aggregate) with periodic anchoring before high volume.
* The outbox dispatcher and WebSocket hub run inside the API process. Fine for one instance; running several needs a
  separate dispatcher and a shared fan-out (Postgres LISTEN/NOTIFY or Redis).
* Approval types are fixed to four. Phase 3 limit checks and Phase 4 legal sign-off will need configurable approval
  policies (rules choosing approvers by product, size and risk).
* Local accounts only; enterprise deployment needs OIDC/SAML federation.

**Next milestone.** Phase 2, Milestone 2.1 — Client Intelligence: trading permissions and counterparty limits first
(later pricing, risk and execution checks depend on them), then UBOs, KYC case workflow with screening adapter, and
client documents.
