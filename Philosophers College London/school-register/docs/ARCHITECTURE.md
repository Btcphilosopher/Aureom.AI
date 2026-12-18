# Architecture

```
 Browser ──HTTPS──► nginx (frontend container)
                      ├── /            static React build (SPA)
                      └── /api/*  ──►  FastAPI (backend container) ──► PostgreSQL 16
                                          │                              ▲
                                          └── encrypted document store   │
                                                                backup sidecar (pg_dump)
```

## Principles in the data model

**Identity is separate from enrolment.**
- `students` holds the permanent identity, and its `child_id` is unique. Legal names, preferred
  names and date of birth sit in the same row, and every correction writes a
  `student_identity_history` row.
- `student_identifiers` records every identifier ever attached to a child: the Child ID, legacy
  IDs retired by a merge, admission numbers and external references.
- `enrolments` connects a child to an institution for a period. `class_memberships` places the
  child in a year group and class within an academic year.

**History is preserved, never overwritten.**
- Admissions, placements, progression, transfers and leaving each close the current enrolment or
  class membership (setting an end date and a status) and open a new one.
- Earlier years are never updated in place.
- The educational journey is *derived* — never stored — from enrolments, class memberships,
  transfers, leaving records and academic records (`services/journey.py`). It therefore always
  reflects the underlying data.
- The profile timeline and the Educational Journey page both use this derivation.

**Integrity rules live in the database as well as the application.** The migration installs
PostgreSQL triggers that hold even when someone bypasses the API:

| Trigger | Rule |
|---|---|
| `trg_child_id_immutable` | A student's `child_id` can never be changed |
| `trg_students_no_delete` | Student rows cannot be deleted |
| `trg_child_identifier_permanent` | Issued identifiers cannot be altered or removed |
| `trg_audit_append_only`, `trg_audit_no_truncate` | Audit entries cannot be updated, deleted or truncated |

Partial unique indexes guarantee:

- one active main enrolment per child
- one active class membership per enrolment
- one current academic year per institution
- globally unique Child IDs, UPNs and ULNs

## Child ID allocation

`id_schemes` defines the prefix, number of digits, separator and an optional Luhn check digit.
Allocation locks the scheme row (`SELECT … FOR UPDATE`) and increments its counter in the same
transaction that inserts the student. Concurrent admissions therefore cannot receive the same
number, and a rolled-back transaction leaves a gap rather than a reused ID. IDs never encode
personal data.

## Duplicate detection

`services/identity.py` scores candidate pairs from four signals: exact and fuzzy name similarity,
date of birth, previous names and identifiers, and postcode. Each score carries its reasons.
Candidates go to a human: in the admissions duplicate step, in the reconciliation queue, or in a
`409` response from direct registration. A merge retires the duplicate's Child ID as a legacy
identifier, moves its history to the surviving record, and marks the duplicate `MERGED`. Nothing
is deleted.

## Access control

`security/access.py` builds a `Principal` from the user's role assignments. Each assignment's
scope expands to a set of institutions:

- global
- an institution group, including its descendants
- a single institution

Every endpoint calls `principal.require(permission, institution_id)`. Pupil-level reads also
check that the child has, or had, an enrolment at an in-scope institution. Records outside the
caller's scope answer `404` rather than `403`, so the API does not reveal that they exist.
Sensitive data — support and safeguarding records, contact restrictions, sensitive documents — is
behind separate permissions, and those fields are encrypted at rest.

## Audit

`services/audit.py` writes one row per significant action, recording:

- who acted, with which roles, and the actor type (user, system or AI)
- the action, the entity, the child, and the stated purpose
- the IP address and a details payload

Each row stores `prev_hash` and `entry_hash = SHA-256(prev_hash + canonical JSON of the entry)`,
which forms a hash chain. `GET /api/audit/verify` (**Security & Audit › Verify chain**)
recomputes the chain and reports the first break, if any. Reads of sensitive records, exports and
downloads are audited as well as writes.

## Backend layout

```
app/main.py            app, middleware (security headers), router registration, production checks
app/core/              settings, database engine/session, AES-GCM field and file encryption
app/security/          passwords (bcrypt), tokens (JWT + server-side sessions), permission catalogue, access
app/models.py          SQLAlchemy models
app/schemas.py         Pydantic request models (strict: unknown fields rejected)
app/services/          domain logic (one module per area); routers stay thin
app/api/               FastAPI routers
app/seed/              reference data, production bootstrap, fictional demo data
alembic/versions/      schema migration including triggers and indexes
tests/                 pytest on PostgreSQL; each test runs in a rolled-back transaction
```

## Frontend layout

```
src/api/client.ts      fetch wrapper: token, JSON, errors from `detail`, downloads with filenames
src/lib/               auth context and permission checks, data hooks, formatting, reference data
src/components/        layout and navigation (permission-gated), UI kit, data table, assistant panel
src/charts/            SVG charts (line, column, horizontal bar) with hover tooltips and a table view
src/pages/             one module per navigation section; student/ holds the 12-tab profile
```

The client stores its access token in `sessionStorage`, so the token is lost when the tab closes.
Navigation items, tabs and actions are hidden when the user's permissions do not cover them, and
routes are guarded as well. The API remains the authority: hiding is a usability measure, not a
security control.
