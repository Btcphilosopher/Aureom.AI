# Barclays Nexus — Architecture

Status: **living document**. Updated at the end of every development phase.
Last revised: Phase 1 (Foundation).

---

## 1. What the platform is

Barclays Nexus is a derivatives transaction operating system. Its organising idea is the
**Nexus Transaction Record (NTR)**: a single record that every department works from, from the
first client enquiry to final settlement and closure.

```
CUSTOMER → SALES → STRUCTURING → PRICING → RISK → CONTRACT → EXECUTION → OBLIGATIONS → SETTLEMENT → PORTFOLIO
   │          │          │           │        │        │           │            │             │            │
   └──────────┴──────────┴───────────┴────────┴────────┴───────────┴────────────┴─────────────┴────────────┘
                                    one transaction record (deal.transaction)
                         one append-only event history (deal.transaction_event)
                           one tamper-evident audit chain (audit.audit_event)
```

Modules do not keep their own copy of a deal. They attach their artefacts (packages, valuations,
approvals, contracts, obligations, payments, margin calls) to the NTR by foreign key and announce
changes as domain events.

## 2. Architectural principles

| # | Principle | Consequence in code |
|---|-----------|---------------------|
| P1 | **One record, many views.** | Every module references `deal.transaction.id`. No module duplicates deal economics. |
| P2 | **Modular monolith first, extractable later.** | One deployable API process. Each module owns a Postgres schema, its own models/service/router, and talks to other modules only through their service functions or domain events. |
| P3 | **State changes are explicit, validated and evidenced.** | Lifecycle changes go through state machines with guards. A guard that fails returns a machine-readable reason. Nothing is marked complete without evidence (approval, signature, payment confirmation). |
| P4 | **Everything consequential is audited, atomically.** | Business change and audit entry are written in the same database transaction. Denied and failed attempts are audited in an independent transaction so a rollback cannot erase them. |
| P5 | **Humans authorise; machines calculate and propose.** | AI assistants and automated jobs may draft and recommend. Executing trades, approving credit, changing terms, signing, moving funds, overriding limits and discharging obligations always need an authorised human action. |
| P6 | **Determinism and provenance for numbers.** | Calculations are pure functions of recorded inputs. Every valuation records model name, version, inputs, market-data timestamp, valuation timestamp, output and validation status. Money is `Decimal`, never float, at the API and DB boundary. |
| P7 | **Honest data.** | Synthetic and simulated data is labelled at the source (`is_synthetic`, `source='SYNTHETIC'`) and in the UI. No invented live prices. Modules that are not yet built say so instead of showing plausible-looking numbers. |
| P8 | **Least privilege by default.** | Every endpoint declares the permission it needs. Data-level (ABAC) policies filter what a permitted user can see. Segregation-of-duties rules are enforced in services, not just in the UI. |
| P9 | **No infrastructure before it is needed.** | Kafka, Temporal, ClickHouse and Redis are designed for (outbox, workflow boundaries, analytical projections) but only introduced in the phase whose functionality needs them. |

## 3. Logical architecture

```
┌──────────────────────────────── Frontend (Next.js / React / TypeScript / Tailwind) ─────────────────────────────┐
│  App shell · role-aware navigation · global search · notifications · live status bar · module workspaces          │
│  Talks to the API through a same-origin /api proxy (httpOnly session cookie + CSRF header); WebSocket for events  │
└───────────────────────────────────────────────────────┬─────────────────────────────────────────────────────────┘
                                                        │ REST (OpenAPI 3.1) + WebSocket
┌───────────────────────────────────────────────────────▼─────────────────────────────────────────────────────────┐
│ API process (FastAPI, Python 3.12+)                                                                               │
│                                                                                                                   │
│  Platform kernel (Phase 1)            Business modules                                                             │
│  ─────────────────────────            ────────────────                                                             │
│  iam        users, roles, sessions,   crm          clients, onboarding, KYC, CRM, pipeline      (P1 core, P2)      │
│             MFA, RBAC/ABAC, SoD       deal         Nexus Transaction Record + lifecycle         (P1)               │
│  audit      hash-chained audit log    product      product catalogue & templates                (P2)               │
│  workflow   approvals engine          structuring  packages, instruments, scenarios             (P3)               │
│  platform   outbox, event bus,        pricing      model registry, valuations, profitability    (P3) ─┐            │
│             notifications, search,    marketdata   provider interface + synthetic adapter      (P3)  │ quant libs │
│             navigation registry       risk         VaR/ES, greeks, limits, stress               (P3) ─┘            │
│  refdata    desks, currencies,        legal        documents, templates, negotiation, e-sign    (P4)               │
│             reference FX, calendars   obligations  obligation register, contractual events      (P4)               │
│                                       execution    trade capture, booking, confirmations        (P5)               │
│                                       settlement   payments, netting, reconciliation            (P5)               │
│                                       collateral   CSA, IM/VM, margin calls, disputes           (P5)               │
│                                       portfolio    positions, P&L, exposures                    (P6)               │
│                                       intelligence AI assistants (RAG, citations, proposals)    (P6)               │
│                                       reporting    management & regulatory reports              (P6)               │
│                                       compliance   controls framework, regulatory adapters      (P2/P6)            │
└────────────┬───────────────────────────────┬──────────────────────────────────────┬─────────────────────────────┘
             │ SQLAlchemy 2 / psycopg 3       │ outbox → event bus                  │ adapters
┌────────────▼──────────────┐   ┌─────────────▼─────────────────┐   ┌───────────────▼─────────────────────────────┐
│ PostgreSQL 16             │   │ In-process bus (P1)            │   │ External systems — simulated until a real,   │
│ one schema per module     │   │ → Kafka topics (P7, optional)  │   │ authorised integration is configured:        │
│ append-only audit/events  │   │ WebSocket fan-out              │   │ market data, KYC/AML, e-signature, venues,   │
└───────────────────────────┘   └────────────────────────────────┘   │ payment rails, trade repositories, IdP/MFA  │
                                                                     └──────────────────────────────────────────────┘
```

### 3.1 Module boundaries

Each module is a Python package `nexus.modules.<name>` (business) or `nexus.platform.<name>`
(kernel) with the same internal layout:

```
models.py    SQLAlchemy tables, all in the module's own Postgres schema
schemas.py   Pydantic request/response models (the public contract)
service.py   business logic; the only entry point other modules may call
policy.py    (optional) ABAC / guard rules
router.py    FastAPI routes: authentication, permission check, delegate to service
```

Dependency rule: `router → service → models`. A module may import another module's **service**
(or read-only query helpers it exports) but never its routers, and must not write another
module's tables. The kernel (`nexus.core`, `nexus.platform.*`) depends on no business module.
`tests/unit/test_architecture.py` enforces the layering mechanically.

### 3.2 Database schemas (Postgres namespaces)

| Schema | Owner module | Phase | Tables |
|--------|--------------|-------|--------|
| `iam` | platform.iam | 1 | `user`, `role`, `permission`, `role_permission`, `user_role`, `user_session` |
| `audit` | platform.audit | 1 | `audit_event` (append-only, hash-chained, DB trigger blocks UPDATE/DELETE) |
| `workflow` | platform.workflow | 1 | `approval_request` |
| `platform` | platform.events / notifications | 1 | `outbox_event`, `notification` |
| `refdata` | platform.refdata | 1 | `desk`, `currency`, `fx_reference_rate` (+ `business_calendar`, `holiday` in P5) |
| `crm` | modules.crm | 1 core / 2 | `legal_entity` (P1); `beneficial_owner`, `kyc_case`, `client_document`, `trading_permission`, `counterparty_limit`, `opportunity`, `interaction`, `proposal` (P2) |
| `deal` | modules.deal | 1 | `transaction`, `transaction_event` |
| `product` | modules.product | 2 | `product`, `product_template`, `lifecycle_event_type` |
| `structuring` | modules.structuring | 3 | `package`, `package_version`, `instrument_leg`, `scenario` |
| `pricing` / `marketdata` / `risk` | quant modules | 3 | `model`, `valuation_run`, `valuation_result`; `curve`, `vol_surface`, `quote_snapshot`; `risk_limit`, `limit_utilisation`, `limit_override`, `stress_scenario` |
| `legal` | modules.legal | 4 | `document`, `document_version`, `clause`, `negotiation_item`, `signature_envelope` |
| `obligations` | modules.obligations | 4 | `obligation`, `obligation_evidence`, `contract_event` |
| `execution` / `settlement` / `collateral` | ops modules | 5 | `execution`, `confirmation`; `payment`, `netting_set`, `reconciliation_break`; `csa`, `margin_call`, `collateral_movement` |

### 3.3 Identifiers

Internal primary keys are UUIDs (non-guessable, safe to expose, extraction-friendly).
Every business object also carries a **human reference** from a Postgres sequence, formatted
by `nexus.core.ids`:

| Object | Format | Example |
|--------|--------|---------|
| Client (legal entity) | `CLI-NNNNNN` | `CLI-000017` |
| Transaction (NTR) | `NTX-YYYY-NNNNNN` | `NTX-2026-000042` |
| Approval | `APR-NNNNNNN` | `APR-0000107` |
| Package (P3) | `PKG-YYYY-NNNNNN` | |
| Document / Contract (P4) | `DOC-…` / `CTR-…` | |
| Obligation (P4) | `OBL-NNNNNNNN` | |
| Trade (P5) | `TRD-YYYY-NNNNNN` | |

## 4. The Nexus Transaction Record

### 4.1 Lifecycle state machine

```
                ┌──────────── reopen (supersedes pending approvals) ───────────┐
                ▼                                                               │
ORIGINATION → STRUCTURING ⇄ PRICING → RISK_REVIEW → DOCUMENTATION → EXECUTION → LIVE → MATURED → CLOSED
     │              │          │           │              │             │         │
     └──────────────┴──────────┴───────────┴──────────────┴─────────────┘         └→ TERMINATED → CLOSED
                                  ↓ (any pre-trade stage)
                               CANCELLED
```

Each transition is a rule `(from, to) → permission + guards + on_enter effects`
(`nexus/modules/deal/lifecycle.py`). Guards return structured reasons, which the API exposes via
`GET /transactions/{id}/transitions` so the UI can show *why* an action is blocked.

| Transition | Permission | Guards (Phase 1) | Effects |
|------------|-----------|------------------|---------|
| ORIGINATION → STRUCTURING | `transaction.originate` | client not offboarded | — |
| STRUCTURING → PRICING | `transaction.structure` | notional, currency, maturity present | — |
| PRICING → RISK_REVIEW | `transaction.submit` | client KYC approved; client active/onboarding | creates RISK and CREDIT approvals bound to the current version |
| RISK_REVIEW → DOCUMENTATION | `transaction.document` | RISK and CREDIT approved **for the current version** | creates LEGAL and COMPLIANCE approvals |
| DOCUMENTATION → EXECUTION | `transaction.document` | LEGAL and COMPLIANCE approved for the current version | — |
| EXECUTION → LIVE | `transaction.execute` | client ACTIVE and KYC approved; trade date supplied | records trade date |
| LIVE → MATURED | `transaction.lifecycle` | maturity date reached | — |
| LIVE → TERMINATED | `transaction.lifecycle` | reason supplied | — |
| MATURED/TERMINATED → CLOSED | `transaction.lifecycle` | *(P4: all obligations discharged with evidence)* | — |
| RISK_REVIEW/DOCUMENTATION → STRUCTURING | `transaction.structure` | reason supplied | supersedes open approvals |
| pre-trade → CANCELLED | `transaction.cancel` | reason supplied | withdraws open approvals |

Later phases register extra guards against the same rules (limit checks in P3, contract
execution evidence in P4, obligation completion in P4/P5) without changing the state machine.

### 4.2 Versioning and approval binding

* Economic terms can be edited only in ORIGINATION, STRUCTURING and PRICING.
* Each edit increments `transaction.version` and writes a `TERMS_AMENDED` event with a field-level diff.
* Approvals record `subject_version`. A guard accepts an approval only if it was granted for the
  **current** version, so any change after approval forces re-approval.
* Concurrent edits are rejected by optimistic locking (`row_version`, HTTP 409).

### 4.3 Approvals and segregation of duties

`workflow.approval_request` is a generic maker-checker engine used by every module. Rules enforced in
`nexus/platform/workflow/service.py`:

1. The decider must hold `approval.decide.<TYPE>`.
2. The decider may not be the requester, nor the owner of the transaction under review.
3. One person may decide at most one approval per transaction version (four eyes across functions).
4. Decisions require a comment, are final, and are audited.
5. Approvals for superseded versions become `SUPERSEDED` and can no longer be decided.

Role assignment also enforces SoD: incompatible role pairs (e.g. TRADER + RISK_OFFICER, TRADER +
OPERATIONS, RELATIONSHIP_MANAGER + CREDIT_OFFICER, SYSTEM_ADMIN + any business-decision role) cannot be
held together, and no user can change their own roles.

## 5. Eventing

1. A service changes state and, **in the same DB transaction**, appends to `deal.transaction_event`
   (business history), `audit.audit_event` (control evidence) and `platform.outbox_event` (integration).
2. The outbox dispatcher (background task in the API process) reads undispatched rows in id order,
   publishes them to the in-process event bus, and marks them dispatched.
3. Subscribers include the WebSocket hub, which forwards events to connected users who are permitted
   to see the underlying record.

Replacing the in-process bus with Kafka is a dispatcher change only (P7). Ordering is per aggregate;
consumers must be idempotent on `event_id`.

**Temporal** is reserved for long-running, timer-driven processes where durability across restarts
matters: settlement cycles, margin-call deadlines, contractual event schedules (P4/P5). Short
request/response workflows (approvals, lifecycle transitions) stay as DB state machines.

## 6. Quantitative architecture (Phase 3 design)

* `nexus.quant` — pure, side-effect-free pricing library (curves, Black-Scholes-Merton,
  Garman-Kohlhagen, binomial, Monte Carlo, barrier, autocallable). Each model is registered with a
  name, semantic version, inputs schema and validation status.
* `pricing.valuation_run` records model, version, full input set, market-data snapshot id and
  timestamp, valuation timestamp, outputs and validation status. Re-running a run with the same
  inputs must reproduce the output bit-for-bit (seeded RNG for Monte Carlo).
* Every price is typed as one of `MODEL_FAIR_VALUE`, `INDICATIVE`, `EXECUTABLE_QUOTE`. Only an
  external venue adapter can produce `EXECUTABLE_QUOTE`; the synthetic adapter never does.
* **Rust** (`nexus-quant-core`, PyO3) for Monte Carlo path generation and portfolio VaR once the
  Python reference implementation is validated — the Python version stays as the test oracle.
* **Julia** for model research notebooks only; nothing in the production request path.
* **R** for statistical validation (VaR backtesting, Kupiec/Christoffersen tests) run in CI as
  independent checks of the Python results.
* `marketdata.Provider` interface with a deterministic `SyntheticProvider` (seeded curves, surfaces,
  futures strips) clearly flagged as synthetic.

## 7. Security architecture (summary — see SECURITY.md)

* Authentication: Argon2id password hashes; opaque random session tokens (only a SHA-256 hash is
  stored); idle and absolute expiry; lockout after repeated failures; TOTP MFA with secrets
  encrypted at rest; pluggable for an enterprise IdP (OIDC/SAML) later.
* Browser sessions use an httpOnly, SameSite=Strict cookie plus a double-submit CSRF token for
  state-changing requests. API clients use `Authorization: Bearer`.
* Authorisation: RBAC (role → permissions) on every endpoint; ABAC policies for data scope
  (desk scoping of transactions, information-barrier flag on restricted clients); SoD in services.
* Audit: append-only, SHA-256 hash-chained, DB-trigger protected, verifiable through the API.
* Environments: `development`, `test`, `staging`, `production`. Startup refuses insecure settings
  (default secret, insecure cookies) outside development/test; synthetic seeding refuses to run in
  production.

## 8. AI architecture (Phase 6 design)

* Assistants run behind a single `intelligence` service with a **tool layer** that only exposes
  read functions already permission-checked for the calling user, plus *proposal* functions that
  create drafts requiring human approval. No tool can execute, approve, sign, transfer or discharge.
* Retrieval-augmented generation over documents and records the user is entitled to; retrieval is
  filtered by the same ABAC policies as the API.
* Every financial or contractual fact in an answer carries a citation (record reference or document
  id + version + clause). Answers without sources are marked as unsourced.
* All prompts, retrieved sources and outputs are logged for model-risk review.

## 9. Deployment

* `docker-compose.yml` runs Postgres, the API and the web app. Images are stateless and 12-factor
  (all configuration via `NEXUS_*` environment variables), with `/health/live` and `/health/ready`
  probes, so they move to Kubernetes without change.
* Migrations run as a separate step (`alembic upgrade head`), never implicitly on API start in
  production.

## 10. Technology decisions

| Decision | Status | Rationale |
|----------|--------|-----------|
| Python 3.12+, FastAPI, SQLAlchemy 2, Alembic, Pydantic 2 | **Adopted (P1)** | Typed contracts, OpenAPI for free, mature DB tooling. |
| PostgreSQL 16, one schema per module | **Adopted (P1)** | Transactional integrity across the deal lifecycle; schemas make later extraction mechanical. |
| Opaque DB-backed sessions | **Adopted (P1)** | Instant revocation and full audit; no JWT key management. Redis cache can front the lookup later. |
| Transactional outbox + in-process bus | **Adopted (P1)** | Reliable events without a broker; Kafka-ready. |
| Next.js (App Router), React 19, Tailwind 4, Recharts | **Adopted (P1)** | As specified. |
| Redis | Deferred → P3 | Market-data cache, pricing cache, multi-instance WebSocket fan-out. |
| Rust (PyO3) | Deferred → P3 | Only once Python reference pricers exist to validate against. |
| Julia, R | Deferred → P3 | Research and independent statistical validation, outside the request path. |
| Temporal | Deferred → P4/P5 | Timer-driven contractual and settlement processes. |
| ClickHouse | Deferred → P6 | Portfolio and risk analytics projections once volumes justify it. |
| Kafka | Deferred → P7 | When a second consumer process or an external subscriber exists. |
