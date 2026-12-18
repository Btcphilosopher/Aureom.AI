# Security

## Controls

| Area | Control |
|---|---|
| Authentication | bcrypt (cost 12) password hashes. Passwords need at least 12 characters, with both letters and digits. Accounts lock for 15 minutes after 5 failed attempts |
| MFA | TOTP (RFC 6238) with QR enrolment. The secret is encrypted at rest. `ENFORCE_MFA=true` makes it mandatory for administrator and DSL roles (`MFA_REQUIRED_ROLES`) |
| Sessions | Short-lived HS256 access tokens bound to a server-side session. A session ends on sign-out, idle timeout (60 minutes), deactivation of the user, or a 12-hour cap. Users can review their sessions in **Security & Audit › Account** |
| Authorisation | Scope-aware RBAC on every endpoint, with separate permissions for sensitive records. Out-of-scope records return 404 |
| Encryption at rest | AES-256-GCM with a random 96-bit nonce per value. Applied to support and safeguarding narratives, contact restrictions, legal-order notes, leaving-reason details, MFA secrets and every uploaded document. Documents are bound to their storage key as associated data and checksummed with SHA-256 |
| Encryption in transit | Terminate TLS in front of the web container. HSTS is sent when `ENVIRONMENT=production` |
| Input | Strict Pydantic models reject unknown fields. Uploads are size-limited. SQL is parameterised through SQLAlchemy, and constraint errors return 409 without leaking SQL |
| Headers | API: `nosniff`, `X-Frame-Options: DENY`, `no-referrer`, `noindex`, a restrictive `Permissions-Policy`, and `Cache-Control: no-store` on API responses. Web: the same, plus a Content-Security-Policy that allows only same-origin scripts and connections |
| Not public | `robots.txt` disallows everything and responses send `X-Robots-Tag: noindex`. No endpoint other than `/api/health` and sign-in works without a token |
| Audit | Hash-chained, append-only audit log, enforced by database triggers. It covers sign-ins, reads of sensitive records, every change, exports with their stated purpose, downloads and assistant use |
| Configuration | In production, the API refuses to start with development keys, with demo mode on, or with MFA enforcement off |
| Backups | Custom-format `pg_dump` plus the encrypted document store, with checksums. Encryption keys are never written into a backup |

## Key management

- `SECRET_KEY` signs access tokens. Rotating it signs everyone out.
- `DATA_ENCRYPTION_KEY` encrypts fields and documents. Keep it in a secrets manager, backed up
  separately from the database. **If it is lost, encrypted fields and documents cannot be
  recovered.** Rotating it requires re-encrypting the data. The ciphertext carries a version
  prefix (`v1`) so that a rotation tool can recognise old values. Plan a rotation as a
  maintenance task, with a backup taken first.

## Hardening checklist for production

- [ ] `ENVIRONMENT=production`, `DEMO_MODE=false`, `ENFORCE_MFA=true`, fresh random keys.
- [ ] Run `python -m app.seed bootstrap` on an empty database. Never load demo data.
- [ ] TLS terminated in front of the web container. Only port 443 exposed.
- [ ] Database not reachable from outside the private network; strong `POSTGRES_PASSWORD`.
- [ ] Backups copied off-host and encrypted at the destination. Restore drill each term.
- [ ] `CORS_ORIGINS` set to the real web origin only.
- [ ] Access review each term (**Security & Audit › Access review**); leavers deactivated
      promptly.
- [ ] Audit chain verified regularly (**Security & Audit › Audit log › Verify chain**).
- [ ] Document storage on an encrypted volume.
- [ ] Container images rebuilt regularly for security updates.

## Reporting a vulnerability

Report suspected vulnerabilities privately to the network's information security contact, not in
a public issue. Follow [DATA_PROTECTION.md](DATA_PROTECTION.md#personal-data-breach-procedure) if
personal data may have been exposed.
