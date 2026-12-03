# Barclays Nexus — Security Architecture

Status: Phase 1. This document states what is implemented and tested, what is designed but not yet built, and what
must be supplied by the deploying organisation. It is not a certification.

## 1. Threat model (summary)

| Threat | Control (Phase 1) | Tested by |
|--------|-------------------|-----------|
| Credential stuffing / brute force | Argon2id hashes; generic failure message; timing equalisation for unknown users; lockout after 5 failures for 15 min; all attempts audited | `test_auth.py::test_failed_login_is_generic_audited_and_locks` |
| Session theft / fixation | 256-bit random opaque tokens, only SHA-256 stored; new session per login; idle (30 min) and absolute (12 h) expiry; revocation on logout, password change, role change, deactivation | `test_idle_timeout_revokes_session`, `test_password_change_revokes_other_sessions` |
| CSRF | httpOnly `SameSite=Strict` session cookie **plus** session-bound HMAC CSRF token in `X-Nexus-CSRF` for unsafe methods | `test_cookie_session_requires_csrf_header_for_unsafe_methods` |
| Cross-site WebSocket hijacking | Origin allow-list; session validated on connect and every 60 s | `test_websocket_requires_valid_session` |
| Privilege escalation | Permission required on every endpoint; roles are data, permissions are code-defined; no self role changes; SoD-incompatible role sets rejected | `test_protected_endpoints_require_authentication`, `test_role_assignment_enforces_sod` |
| Horizontal data access | ABAC: desk scoping for transactions; information-barrier flag for clients; 404 for out-of-scope records; same policy in SQL (lists, search, dashboard, WebSocket) and Python (single records) | `test_sql_and_python_visibility_policies_agree`, `test_information_barrier_hides_restricted_client`, `test_websocket_fanout_respects_data_access` |
| Insider fraud (maker = checker) | Approvals: requester ≠ decider, subject owner ≠ decider, one decision per person per subject version, DB check constraint `decided_by <> requested_by`; KYC/activation only by compliance | `test_british_energy_holdings_end_to_end`, `test_rm_cannot_approve_own_client_kyc` |
| Approval of different terms than executed | Approvals bound to the terms `version`; any economic amendment increments it; guards accept current-version approvals only; terms locked while under review | `test_british_energy_holdings_end_to_end` |
| Audit tampering | Append-only trigger on `audit.audit_event` and `deal.transaction_event`; SHA-256 hash chain over canonical JSON including sequence id; `/api/v1/audit/verify` recomputes the chain | `test_audit_chain_detects_tampering`, `test_append_only_trigger_blocks_changes` |
| Lost evidence of denied actions | Denials and failures queued on the request context and written in a fresh transaction **after** rollback | `test_permission_denied_is_audited_after_rollback` |
| Second-factor bypass / replay | TOTP (RFC 6238), secrets encrypted at rest (Fernet, HKDF-derived key), ±1 step window, last-used step stored to block replay; MFA-pending sessions only reach MFA endpoints | `test_mfa_enrolment_and_enforcement`, `test_totp_accepts_current_code_and_blocks_replay` |
| Insecure deployment | Startup refuses staging/production with default secret, insecure cookies or the development DB password; seed refuses outside development/test | `test_production_refuses_insecure_defaults` |
| Staff enumeration via pickers | `/directory/users` requires a client/deal-creation or admin permission, returns active staff only and no email, MFA or lock state; search input wildcards escaped | `test_staff_directory_is_minimal_and_permissioned` |
| Clickjacking / MIME sniffing / caching | `X-Frame-Options: DENY`, `nosniff`, `Referrer-Policy: no-referrer`, `Cache-Control: no-store` on API | `test_search_and_system_endpoints` |

## 2. Authentication

* **Passwords**: Argon2id (argon2-cffi defaults, RFC 9106 profile), transparently re-hashed when parameters change.
  Policy: ≥ 12 characters, 3 of 4 character classes, must not contain the username.
* **Sessions**: opaque tokens. Browsers receive them only in an httpOnly cookie; API clients use `Authorization: Bearer`.
* **MFA**: TOTP enrolment (`/auth/mfa/enrol` → `/auth/mfa/confirm`), verification (`/auth/mfa/verify`).
  `NEXUS_MFA_ENFORCED=true` forces enrolment for every user. **Production recommendation:** federate to the
  enterprise IdP (OIDC/SAML with phishing-resistant MFA) and keep local TOTP only for break-glass accounts.
  The `iam` service boundary is where an `IdentityProvider` adapter will be added (Phase 7).

## 3. Authorisation

* **RBAC**: 40 permissions, 13 roles (`nexus/platform/iam/permissions.py`). `python -m nexus.cli bootstrap` makes the
  database match the catalogue; changes are audited.
* **ABAC**: `nexus/modules/deal/policy.py`, `nexus/modules/crm/policy.py`.
* **Segregation of duties**: incompatible role pairs (e.g. TRADER/RISK_OFFICER, STRUCTURER/CREDIT_OFFICER),
  exclusive roles (SYSTEM_ADMIN, AUDITOR), maker-checker and four-eyes rules in the approvals engine. The system
  administrator has no business permissions.

## 4. Audit and record keeping

Every state change writes an audit entry atomically with the change: actor, session, IP, request id, action,
resource, outcome and a structured diff. Login successes and failures, permission denials, data-scope denials, guard
failures and SoD violations are all recorded. Retention: entries are never updated or deleted by the application;
retention and archival (UK recordkeeping, MiFID II record-keeping periods) are an operational policy to implement
with partitioning and WORM storage export (Phase 7). For stronger tamper evidence, periodically anchor the head hash
(returned by `/audit/verify`) in an external system.

## 5. Data protection

* **In transit**: TLS terminates at the ingress/load balancer in deployed environments; set `NEXUS_COOKIE_SECURE=true`.
* **At rest**: database/volume encryption is provided by the platform (cloud KMS-encrypted volumes or TDE). The
  application additionally encrypts MFA secrets. Future sensitive fields (bank account details, UBO identity data)
  use the same `encrypt_field` helper.
* **Secrets**: only via environment variables injected from a secrets manager. `NEXUS_SECRET_KEY` rotation
  requires re-encrypting MFA secrets (tooling planned).
* **UK GDPR**: personal data in Phase 1 is limited to staff identity and synthetic client contact data. Data
  subject rights, retention schedules and UBO personal data handling are part of Phase 2 (Client Intelligence).

## 6. Environments

`development`, `test`, `staging`, `production` via `NEXUS_ENVIRONMENT`. Development/test allow the synthetic seed
and development defaults; staging/production refuse them. The web sign-in page lists the synthetic demo accounts
only when the API reports `development` or `test`. Use separate databases and secrets per environment.

## 7. AI controls (Phase 6 design)

AI assistants will call only permission-checked read tools and proposal tools that create drafts awaiting human
approval. They cannot execute trades, approve credit, change contractual terms, sign, move funds, override limits or
discharge obligations. Every answer involving a financial or contractual fact cites its source record or document.

## 8. Known gaps (tracked in DEVELOPMENT_PLAN.md)

* No enterprise IdP federation yet; local accounts only.
* No rate limiting beyond account lockout (add at ingress or with Redis in Phase 3).
* Audit chain lock serialises audited writes (adequate for current volumes; partitioned chains later).
* No dependency/container vulnerability scanning in CI yet (Phase 7).
* No admin MFA reset or account recovery flow yet.
