# Barclays Nexus — API Reference and Integration Specifications

The machine-readable contract is `docs/openapi.json` (regenerate with `make openapi`). A running API also serves
interactive documentation at `/api/docs` (Swagger UI) and `/api/redoc`. This document explains the conventions, the
endpoints implemented in Phase 1, and the adapter contracts for external systems in later phases.

## 1. Conventions

| Topic | Rule |
|-------|------|
| Base path | `/api/v1` (health probes at `/health/*`) |
| Authentication | `POST /auth/login` returns `{token, csrf_token, mfa_required, expires_at}` and sets the `nexus_session` (httpOnly) and `nexus_csrf` cookies. API clients send `Authorization: Bearer <token>`. Browser clients use the cookie and must send `X-Nexus-CSRF: <csrf_token>` on POST/PUT/PATCH/DELETE. |
| Identifiers | Records are addressed by human references: `CLI-000123`, `NTX-2026-000042`, `APR-0000017`. Users by UUID. |
| Money | Decimal strings, e.g. `"500000000.000000"`, with an ISO 4217 `currency`. Never floats. |
| Times | ISO 8601 with offset (UTC). Business dates `YYYY-MM-DD`. |
| Concurrency | Mutations of clients and transactions require `expected_row_version`; a mismatch returns 409 `STALE_VERSION`. |
| Lists | `?page=1&page_size=50` (max 200) → `{items, total, page, page_size}`. |
| Partial updates | PATCH applies only the fields sent. Omitted = unchanged; `null` = clear an optional field (client updates also treat blank text as `null`); clearing a required field returns 422 `REQUIRED_FIELD`. |
| Visibility | Records outside the caller's data scope (desk, information barrier) return **404**. |
| Errors | `application/problem+json` (RFC 7807) — see below. |
| Request tracing | Every response carries `X-Request-ID` (an incoming one is honoured); it is stored on audit entries. |

### Error format

```json
{
  "type": "https://nexus.example/problems/guard-failed",
  "title": "Transition blocked",
  "status": 409,
  "detail": "PRICING → RISK_REVIEW is blocked.",
  "code": "GUARD_FAILED",
  "blockers": ["Client KYC must be APPROVED (currently IN_REVIEW)."],
  "request_id": "6f1c…"
}
```

Stable codes: `UNAUTHENTICATED`, `INVALID_CREDENTIALS`, `SESSION_EXPIRED`, `MFA_REQUIRED`, `MFA_ENROLMENT_REQUIRED`,
`CSRF_FAILED`, `PERMISSION_DENIED` (with `required`), `NOT_FOUND`, `VALIDATION_FAILED` (with `errors`),
`STALE_VERSION`, `INVALID_TRANSITION`, `GUARD_FAILED` (with `blockers`), `TERMS_LOCKED`, `SEGREGATION_OF_DUTIES`
(with `blockers` for approvals or `conflicts` for role sets), `APPROVAL_CLOSED`, `INVALID_LEI`, `DUPLICATE_LEI`, `DUPLICATE_CLIENT`, `KYC_NOT_APPROVED`,
`UNKNOWN_CURRENCY`, `SELF_ROLE_CHANGE`, `SELF_DEACTIVATION`, `SESSION_INVALID`, `WEAK_PASSWORD`,
`INVALID_CURRENT_PASSWORD`, `MFA_ALREADY_ENABLED`, `REQUIRED_FIELD`, `INVALID_RM`, `UNKNOWN_ROLE`.

## 2. Endpoints (Phase 1)

| Method | Path | Permission | Purpose |
|--------|------|-----------|---------|
| GET | `/health/live`, `/health/ready` | public | Liveness; readiness (DB reachable, migration revision) |
| GET | `/system/info` | public | Version, environment, `data_mode: SYNTHETIC`, notice |
| POST | `/auth/login` | public | Password sign-in |
| POST | `/auth/mfa/verify` | MFA-pending session | Complete sign-in with TOTP |
| POST | `/auth/mfa/enrol`, `/auth/mfa/confirm` | session | TOTP enrolment |
| POST | `/auth/password` | session | Change own password; revokes other sessions |
| POST | `/auth/logout` | session | Revoke session, clear cookies |
| GET | `/auth/me` | session | User, roles, effective permissions, CSRF token |
| GET | `/navigation` | session | The 17 workspaces + record views the caller may open, with phase status |
| GET | `/search?q=` | session | Clients, transactions, approvals, users — each provider applies its own permission and data scope |
| GET | `/refdata/desks`, `/refdata/currencies` | session | Reference data |
| GET | `/directory/users?role=&q=` | any of `client.create`, `client.update`, `transaction.create`, `admin.users.read` | Active staff for pickers: id, username, name, job title, desk, roles — no email, MFA or lock state |
| GET | `/dashboard/executive` | `dashboard.view` | KPIs, pipeline, exposure by family/desk/currency, approvals, maturities, alerts — over the caller's visible records |
| GET | `/clients` | `client.read` | Filter `q`, `status`, `kyc_status`, `client_type`, `relationship_manager_id` |
| POST | `/clients` | `client.create` | Onboard a legal entity (LEI check digits validated) |
| GET | `/clients/{ref}` | `client.read` | Client detail |
| PATCH | `/clients/{ref}` | `client.update` or `client.kyc_manage` | Update; status/KYC/risk fields need `client.kyc_manage` |
| GET | `/transactions` | `transaction.read` | Filter `q`, `stage` (repeatable), `client_id`, `desk_id`, `product_family`, `mine`, `stale` (pre-trade, idle ≥ 21 days — the dashboard alert's rule), `sort` |
| POST | `/transactions` | `transaction.create` | Register an enquiry (stage ORIGINATION) |
| GET | `/transactions/{ref}` | `transaction.read` | Record + event history + available transitions with blockers |
| PATCH | `/transactions/{ref}` | `transaction.structure` (or owner in ORIGINATION) | Amend terms; economic changes increment `version` and supersede open approvals |
| POST | `/transactions/{ref}/transitions` | rule-specific | `{target, expected_row_version, reason?, trade_date?}` |
| GET | `/approvals` | `approval.read` | Paged; filter `status`, `approval_type`, `actionable=true`, `subject_ref`; pending first, then newest |
| GET | `/approvals/{ref}` | `approval.read` | Detail incl. `can_decide` and SoD `blockers` for the caller |
| POST | `/approvals/{ref}/decision` | `approval.decide.<TYPE>` | `{decision: APPROVE|REJECT, comment}` — maker-checker enforced |
| GET | `/notifications` | session | Own notifications (`unread_only`) |
| POST | `/notifications/read` | session | Mark some (`ids`) or all read |
| GET | `/audit/events` | `audit.read` | Filter `action` prefix, `outcome`, `actor`, `resource_ref` |
| POST | `/audit/verify` | `audit.verify` | Recompute the hash chain; returns validity and head hash |
| GET/POST | `/admin/users` | `admin.users.read` / `admin.users.manage` | List / create users |
| PATCH | `/admin/users/{id}` | `admin.users.manage` | Profile, desk, activation |
| PUT | `/admin/users/{id}/roles` | `admin.users.manage` | Replace roles (SoD-checked; not self) |
| GET | `/admin/roles`, `/admin/permissions` | `admin.roles.read` | Role and permission catalogue |
| WS | `/ws` | session (cookie or `?token=`) | Real-time events, filtered per connection by the same data-scope policies |

### Lifecycle transitions

`GET /transactions/{ref}` returns `transitions[]`:

```json
{ "target": "RISK_REVIEW", "label": "Submit for risk & credit review", "kind": "forward",
  "permitted": true, "allowed": false, "requires_reason": false, "requires_trade_date": false,
  "required_permission": "transaction.submit",
  "blockers": ["Client KYC must be APPROVED (currently IN_REVIEW)."] }
```

`permitted` = the caller holds the permission; `allowed` = permitted and no blockers. Clients render blockers rather
than re-implementing rules. Full rule table: `docs/ARCHITECTURE.md` §6.

### WebSocket messages

```json
{"type": "transaction.stage_changed", "aggregate_type": "transaction", "aggregate_id": "…",
 "payload": {"reference": "NTX-2026-000042", "from": "PRICING", "to": "RISK_REVIEW"}, "occurred_at": "…"}
```

Types in Phase 1: `system.connected`, `system.heartbeat`, `transaction.created|amended|stage_changed`,
`approval.requested|decided|closed`, `client.created|updated`.

## 3. Integration adapter specifications

The specification requires integrations with market data, trading venues, confirmation platforms, payment rails,
custodians and regulatory repositories. Each is an **adapter behind a port** (a Python `Protocol` in the owning
module). Every port ships with a deterministic `Simulated…` implementation used in development and tests; live
implementations are added only with independently configured credentials, contractual authorisation and a
separate security review. **No live adapter is enabled by default, and none exists in Phase 1.**

Common rules for all adapters:

* Selected by configuration (`NEXUS_<PORT>_ADAPTER=simulated|<vendor>`); production refuses `simulated` for ports
  marked *production-critical* unless `NEXUS_DATA_MODE=SYNTHETIC`.
* Every inbound datum records `source`, `source_timestamp`, `received_at` and a quality flag; simulated data is
  tagged `SYNTHETIC` end to end and shown with a visible badge in the UI.
* Outbound instructions (orders, payments, confirmations, regulatory reports) are created as records in Nexus first,
  pass their approvals, and are then sent via the outbox — never directly from a request handler. Acknowledgements
  and rejections are stored as events against the same Transaction Record.
* Idempotency keys on every outbound message; inbound webhooks verified by signature and replay window.
* Circuit breaking and timeouts; failures raise operational alerts, never silent retries of financial instructions.

| Port (module, phase) | Operations | Simulated implementation |
|----------------------|------------|--------------------------|
| `MarketDataProvider` (pricing, P3) | `snapshot(instruments, as_of)`, `curve(curve_id, as_of)`, `vol_surface(id, as_of)`, `fixings(index, from, to)` | Deterministic curves and surfaces generated from a seed and date; flagged `SYNTHETIC`; never presented as live prices |
| `ReferenceDataProvider` (refdata, P2) | `lei_lookup(lei)`, `holiday_calendar(code, year)`, `fx_reference(date)` | Bundled synthetic calendars (weekends + fixed holidays) and FX reference rates |
| `ScreeningProvider` (crm/compliance, P2) | `screen_entity(name, country)`, `screen_person(...)` → hits with scores | Rule-based matches against a synthetic watch-list |
| `ExecutionVenue` (execution, P5) | `submit_order`, `amend`, `cancel`, `on_fill` | In-process matching against simulated quotes; fills are synthetic |
| `ConfirmationPlatform` (contract, P4) | `send_confirmation`, `on_affirmation`, `on_dispute` | Auto-affirms after a delay unless terms mismatch |
| `PaymentRail` (settlement, P5) | `submit_instruction(pain.001-like)`, `on_status(pacs.002-like)` | Ledger-only simulator; **no connection to real payment rails** |
| `Custodian` (collateral, P5) | `positions(account)`, `move_collateral(instruction)` | Synthetic custody ledger |
| `TradeRepository` (compliance, P5) | `report(event)` (EMIR/UK EMIR, MiFIR schemas), `on_ack` | Schema-validates and acknowledges locally |
| `IdentityProvider` (iam, P7) | OIDC/SAML login, group→role mapping | Local accounts (current implementation) |
| `DocumentStore` (contract, P4) | `put`, `get`, `hash`, retention lock | Local filesystem/Postgres large objects with SHA-256 |
| `LLMProvider` (ai, P6) | `complete(messages, tools)` | Deterministic stub that echoes retrieved sources; tool calls restricted to read/propose |
