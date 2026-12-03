# Barclays Nexus — Development Plan & Progress Log

This file is the persistent plan. Any engineer (or agent) resuming work should read this first,
then `ARCHITECTURE.md`, then `CONVENTIONS.md`. Update the **Status** column, the **Progress log**
and **Next milestone** at the end of every working session.

Legend: ✅ done and tested · 🟡 partial · ⬜ not started

---

## Phase overview

| Phase | Scope | Status |
|-------|-------|--------|
| 1 — Foundation | Repo, schema, auth, RBAC/ABAC/SoD, audit chain, approvals engine, Transaction Record + lifecycle, core clients, dashboard, search, notifications, events/WebSocket, app shell | ✅ (see checklist) |
| 2 — Commercial | Client Intelligence (UBO, KYC/AML cases, documents, limits, trading permissions), CRM & pipeline, proposals/term-sheet PDFs, Product Marketplace | ⬜ |
| 3 — Quantitative | Market-data interface + synthetic provider, curves, pricing models, valuation records, package builder, scenarios, profitability/xVA, risk analytics & limits | ⬜ |
| 4 — Legal | Templates (ISDA/Schedule/CSA/confirmations), DOCX/PDF generation, negotiation workspace, e-signature adapter, obligations register, contractual event engine | ⬜ |
| 5 — Operations | Trade capture & booking, confirmations, payments, calendars/day counts, netting, reconciliation, collateral & margin | ⬜ |
| 6 — Intelligence | AI assistants with RAG + citations, reporting, portfolio analytics, advanced search | ⬜ |
| 7 — Integration & hardening | Cross-module scenarios, security testing, performance, model validation, resilience, Kafka/Temporal where justified | ⬜ |

The **mandatory end-to-end scenario** (British Energy Holdings Ltd, £500m energy hedge — spec
Part XVI) is the acceptance test for the platform. It needs Phases 2–5. The Phase 1 portion — enquiry,
client onboarding and KYC approval by compliance, structuring, risk/credit/legal/compliance approvals bound to the
terms version, execution, maturity, closure and audit-chain verification — runs as an automated test:
`backend/tests/integration/test_lifecycle_scenario.py::test_british_energy_holdings_end_to_end`. Pricing,
hedge-effectiveness, contract generation, obligations, payments and collateral steps wait for their phases.

---

## Phase 1 — Foundation (checklist)

| Item | Status | Where |
|------|--------|-------|
| Repository structure, tooling, Makefile, env examples | ✅ | `/`, `backend/pyproject.toml`, `.env.example` |
| Configuration with environment guards (dev/test/staging/prod) | ✅ | `backend/nexus/core/config.py` |
| Database schema + Alembic migration `0001_foundation` | ✅ | `backend/migrations/` |
| Reference data: desks, currencies, synthetic FX reference rates | ✅ | `nexus/platform/refdata` |
| Authentication: Argon2id, opaque sessions, idle/absolute expiry, lockout, logout | ✅ | `nexus/platform/iam` |
| MFA: TOTP enrolment/verification, encrypted secrets, replay protection, enforcement flag | ✅ | `nexus/platform/iam/security.py`, `iam/service.py` |
| CSRF double-submit for cookie sessions | ✅ | `nexus/platform/iam/deps.py` |
| RBAC: permission catalogue, 13 roles, endpoint guards | ✅ | `nexus/platform/iam/permissions.py` |
| ABAC: desk-scoped transactions, information-barrier clients | ✅ | `nexus/modules/deal/policy.py`, `nexus/modules/crm/policy.py` |
| SoD: incompatible roles, self-role-change ban, maker-checker | ✅ | `iam/service.py`, `workflow/service.py` |
| Audit log: append-only, hash chain, DB trigger, verify endpoint, denial logging | ✅ | `nexus/platform/audit` |
| Approvals engine (maker-checker, version binding, supersede) | ✅ | `nexus/platform/workflow` |
| Nexus Transaction Record + lifecycle state machine + guards + versioning | ✅ | `nexus/modules/deal` |
| Clients (core legal-entity record) CRUD | ✅ | `nexus/modules/crm` |
| Executive dashboard API (real aggregates only) | ✅ | `nexus/modules/dashboard` |
| Global search | ✅ | `nexus/platform/search` |
| Notifications | ✅ | `nexus/platform/notifications` |
| Transactional outbox + event bus + WebSocket | ✅ | `nexus/platform/events` |
| Navigation registry (role-filtered, phase-aware) | ✅ | `nexus/platform/navigation.py` |
| Admin API: users, roles, permissions; audit event viewer + chain verification | ✅ | `iam/router_admin.py`, `audit/router.py` |
| Synthetic dataset (deterministic, backdated history through the service layer) | ✅ | `backend/nexus/seed/` |
| Unit + integration tests against real Postgres | ✅ | `backend/tests/` |
| Frontend: login + MFA, shell, role-filtered navigation, dashboard, origination board, transactions, clients, approvals, admin (users, roles, audit), search, notifications, live updates, planned-module pages | ✅ | `frontend/` |
| Docker: API and web images; Compose (Postgres → migrate + seed → API → web), verified end to end with browser checks | ✅ | `backend/Dockerfile`, `frontend/Dockerfile`, `docker-compose.yml` |
| Docs: README, architecture, conventions, security, API + adapter specs, plan/roadmap, OpenAPI | ✅ | `README.md`, `docs/` |

---

## Phase 2 — Commercial systems (next)

Milestone 2.1 — Client Intelligence
* `crm.beneficial_owner` (UBO tree, % holdings, PEP/sanctions flags), corporate structure (parent/child entities).
* `crm.kyc_case` workflow (document checklist, screening result via `KycProvider` adapter with a simulated provider, four-eyes approval through `workflow`), periodic review dates driving dashboard alerts.
* `crm.client_document` metadata + object-storage adapter (local filesystem in dev, S3-compatible later).
* `crm.trading_permission` (product families allowed per client) and `crm.counterparty_limit`; lifecycle guards consult both.
* Client 360 view: contracts, transactions, obligations (as later phases land), revenue.

Milestone 2.2 — Sales & Origination
* `crm.opportunity` as a 1:1 extension of the Transaction Record in ORIGINATION (probability, expected close, competition, next step) — not a separate deal record.
* Interactions (meetings, calls, notes), forecasting, conversion analytics, RM performance.
* Proposal and indicative term-sheet PDF generation (ReportLab), watermarked "INDICATIVE — NOT AN OFFER", versioned, linked to the transaction version they describe.

Milestone 2.3 — Product Marketplace
* `product.product` catalogue covering all families in spec Part IV, each with JSON-schema term definitions, validation rules, pricing-method reference, contractual field map and lifecycle event types.
* Transaction terms validated against the selected product template.

## Phase 3 — Quantitative systems

* 3.1 Market data: `Provider` interface, `SyntheticProvider` (seeded GBP/EUR/USD OIS curves, FX spots/vols, Brent/NBP/power forward strips, equity spots/vols), snapshot persistence.
* 3.2 Pricing library `nexus.quant`: discounting, swaps, FX forwards, Garman-Kohlhagen, BSM, binomial, Monte Carlo, implied vol, greeks, commodity swaps with convenience-yield/storage, barriers, autocallables. Each with independent test oracles (closed forms, put-call parity, convergence tests).
* 3.3 Valuation records with full provenance; `MODEL_FAIR_VALUE` vs `INDICATIVE` vs `EXECUTABLE_QUOTE`.
* 3.4 Package builder (structuring) bound to transaction versions; scenario comparison.
* 3.5 Profitability: client price vs fair value, spread, CVA/FVA/KVA approximations (labelled), risk-adjusted return.
* 3.6 Risk: historical/parametric VaR, ES, stress scenarios, configurable limits wired as lifecycle guards with audited override approval.
* 3.7 Rust Monte Carlo core (PyO3) validated against the Python reference.

## Phase 4 — Legal systems
* Document templates (ISDA Master, Schedule, CSA, confirmations) populated only from approved transaction data; DOCX (python-docx) and PDF (ReportLab).
* Contract state machine DRAFT → NEGOTIATION → APPROVED → EXECUTED → ACTIVE → AMENDED → MATURED → CLOSED (+ TERMINATED, DISPUTED).
* Negotiation workspace: clause diff, proposed/accepted/rejected provisions, issues, comments.
* `SignatureProvider` adapter with simulated provider; delivery and execution evidence.
* Obligations register generated from executed contracts; contractual event engine (resets, payments, exercise windows, barriers, maturities); evidence-gated completion.

## Phase 5 — Operational systems
* Business-day calendars, day-count conventions, date adjustment rules.
* Trade capture/booking, confirmations, simulated venue adapter.
* Payments: schedules, netting, instructions (simulated rails only), reconciliation, fails, disputes.
* Collateral: CSA parameters, IM/VM calculation, eligibility, haircuts, margin calls, disputes; calculated vs confirmed clearly separated.

## Phase 6 — Intelligence
* Assistants per spec Part XII via `intelligence` service; RAG with ABAC-filtered retrieval; citations; proposal-only tools.
* Reporting module; portfolio analytics (ClickHouse projection if needed); advanced search.

## Phase 7 — Integration & hardening
* Full British Energy Holdings scenario end-to-end in an automated test and a guided UI walkthrough.
* Security testing (authz matrix tests per endpoint, dependency scanning), performance (load tests on lifecycle and search), model validation pack, backup/restore and resilience drills.

---

## Progress log

### Session 1 — 2026-12-03 — Phase 1 Foundation
* Built the backend kernel (IAM, audit chain, approvals, outbox/events, notifications, refdata, search, navigation),
  the CRM client record, the Transaction Record with its lifecycle, and the executive dashboard.
* Migration `0001_foundation` (upgrade and downgrade verified); deterministic synthetic seed: 19 users, 18 clients,
  31 transactions across every stage, 88 approvals, 417 audit events, chain verified.
* Tests: **58 passed** (unit + integration against PostgreSQL 16), stable across repeated runs.
* Web frontend (Next.js 16, React 19, Tailwind 4): production build, lint and typecheck clean; Playwright checks
  across roles with no console or server errors.
* Gaps found while building the UI, fixed in the API with tests: `stale` transaction filter matching the dashboard
  alert; approvals list paged; explicit `null` clears optional client/transaction fields (required ones → 422
  `REQUIRED_FIELD` instead of a database error); `/directory/users` staff picker for non-admins; comma-separated
  `NEXUS_ALLOWED_ORIGINS` (as documented) now parses; demo accounts shown on the login page only in
  development/test.
* Docker: both images build; `docker compose up` runs PostgreSQL → migrate (migrations, role sync, seed) → API →
  web, and the browser checks pass against the containers.
* Full report (files, unfinished work, architectural problems): `README.md` → "Development status".

### Known gaps carried forward
* Client record is the core legal entity only: no UBOs, KYC case workflow, documents, limits or trading permissions.
* Approvals are generic (RISK, CREDIT, LEGAL, COMPLIANCE) with no limit checks or pricing evidence behind them.
* `terms` is free-form JSON until product templates exist (Milestone 2.3); only completeness is checked.
* Audit writes are serialised by one advisory lock: fine at current volume, a throughput ceiling later.
* Outbox dispatcher and WebSocket hub run in the API process; a separate worker is needed before scaling out.
* No IdP federation, rate limiting, admin MFA reset, or CI pipeline yet.
* The dashboard reads at most 500 pending approvals per user; replace with aggregate queries before large volumes.
* No automated frontend test suite in the repository yet (browser checks were run ad hoc); add Playwright tests
  for the main flows when CI is set up.

---

## Next milestone

**Phase 2, Milestone 2.1 — Client Intelligence.** Start with `crm.trading_permission` and
`crm.counterparty_limit`, because Phase 3 limit guards and Phase 5 execution checks depend on them.
