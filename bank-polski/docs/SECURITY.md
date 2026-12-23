# Security

## Controls

| Area | Implementation |
|---|---|
| Sign-in | Argon2id passwords and a time-based code (TOTP). A code works once. Five failures lock the account for 15 minutes; attempts are also limited per user and, more generously because a branch shares one, per address. |
| Sessions | Random tokens, stored only as a hash. They end after 20 minutes without use or after 8 hours. Changing a password ends all other sessions of the user; administrators see all sessions and can end them. |
| Sensitive actions | Customer payments, approvals, disbursements, the end of day and changes of rights require a fresh code, valid for five minutes (step-up). |
| Permissions | 25 roles. Every endpoint names the permission it needs; a customer sees only their own records. The interface hides what the API would refuse, it does not decide. |
| Four eyes | Credit decisions and write-offs, large payments, all treasury and securities deals, adjustments, KYC decisions, rights, risk limits and regulatory reports need a second person. A database trigger enforces it. |
| Personal data | PESEL, identity documents and second-factor secrets are encrypted with AES-256-GCM, one data key per value, wrapped by a master key. Search uses a keyed hash. Values are shown masked. |
| Keys | `KeyProvider` interface for an HSM or cloud KMS. Production does not start with development keys. |
| Transport | TLS ends at the ingress. PostgreSQL and Redis connections use TLS in the test and production overlays. Traffic inside the cluster is restricted by network policies; for encryption there, add a service mesh. |
| Audit | Every change, and every refused one, is recorded with user, address and request number. The records form a hash chain and cannot be changed by the services. |
| Browser | Strict content security policy without inline scripts or styles, no framing, no caching of data. The session token lives in `sessionStorage` and ends with the tab. |
| Containers | Unprivileged user, read-only file system, no capabilities. Python dependencies are pinned with hashes. |
| Environments | Development, test and production are separate clusters with separate databases, keys and vault paths. Synthetic data cannot be created in production; real data must not be copied out of it. |

## Threat model

| Threat | Protection | What remains |
|---|---|---|
| Stolen password | second factor, lock, rate limit | TOTP can be phished in real time. FIDO2 would prevent that. |
| Stolen session token | short lifetime, step-up for payments, strict content policy | It can read data until it ends. |
| Customer reads another customer's data | the customer number comes from the session, never from the request; tests for foreign ids | |
| Employee steals money | permissions, four eyes, audit, alerts, independent verification of the ledger | Two people acting together. Watch unusual pairs of approvals. |
| Administrator grants rights to themselves | rights need the approval of the security officer | |
| Compromised service | role without rights to the ledger tables, network policies | The service can still post valid journals and read the tables of other services, because all services use one database role. |
| Database administrator changes entries | seals and audit chain make it visible; the ledger engine recomputes every five minutes | Whoever controls the database can recompute the chain too. Copy each daily seal to storage outside their control. |
| Payment sent twice | idempotency keys, no repetition by the gateway, unique constraints | |
| SQL injection | parameters only; no text from requests in SQL | |
| Overload | limits at the gateway and per user, time limits in the database | Large attacks need protection in front of the bank. |
| Loss of a site | see DISASTER-RECOVERY | |
| Supply chain | lock files with hashes for Python, npm and Rust | Base images are tagged, not pinned: pin their digests in the registry of the bank. |

## Open points

- **Dynamic linking (PSD2 RTS art. 5).** The code confirms the session for five minutes, not one amount and payee. Before serving customers, the confirmation must be bound to the payment and shown on a second device.
- **Open banking.** Consents are recorded and can be withdrawn, but there is no interface for third parties with eIDAS certificates.
- **Fraud detection** for customer payments is limited to the AML rules.
- **Local key provider.** It keeps the master key in memory and is meant for development and test.
- **No external test** has taken place. A penetration test and a code review by a third party belong before any real use.

## Development code

`GET /api/v1/identity/development/code/{user}` returns the current second factor so that the synthetic users can sign in. It answers with 404 when `BP_ENV=production`. A test installation with this endpoint must not be reachable from the internet.
