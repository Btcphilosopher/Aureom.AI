# API guide

The API is JSON over HTTPS under `/api`. Its interactive OpenAPI documentation is served at
`/api/docs` (Swagger UI) and `/api/redoc`, and the machine-readable schema at
`/api/openapi.json`. This page covers the conventions; the OpenAPI schema is the reference for
every field.

## Authentication

```http
POST /api/auth/login            {"email": "...", "password": "..."}
→ {"access_token": "...", "token_type": "bearer", "expires_in": 1800}
→ or {"mfa_required": true, "mfa_challenge": "..."}

POST /api/auth/mfa/verify       {"challenge": "...", "code": "123456"}
→ {"access_token": "...", ...}
```

Send the token as `Authorization: Bearer <token>`. Tokens are bound to a server-side session:
signing out (`POST /api/auth/logout`), deactivating the user, or idle timeout ends the session,
whatever the token's expiry. `GET /api/auth/me` returns the user, their role assignments and
their effective permissions.

## Errors

| Status | Meaning |
|---|---|
| 400 / 422 | Invalid input; `detail` says what |
| 401 | Not signed in, or session ended |
| 403 | `Missing permission: <code>` — the role does not cover this action |
| 404 | Not found **or outside your scope** — the API does not confirm that out-of-scope records exist |
| 409 | Conflicts with existing records (unique constraint, workflow state) |

## Conventions

- **Identifiers.** Records use UUIDs internally. Use `GET /api/students/lookup/{child_id}` to
  resolve a Child ID. Retired IDs resolve to the surviving record, with `redirected_from` set.
- **Lists.** Paged endpoints accept `page` and `page_size` and return
  `{"items": [...], "total": n, "page": p, "page_size": s}`.
- **Scope.** Endpoints that act on one school take `institution_id`. Omitting it on a list returns
  everything within the caller's scope.
- **Purpose.** Exports and downloads of identifiable data require `purpose`. It is stored in the
  audit log.
- **History.** Corrections to identity create identity-history rows. Enrolments, placements and
  journey entries are closed, never edited away. There are no endpoints that delete a child, a
  journey entry or an audit entry.

## Endpoint groups

| Group | Base paths |
|---|---|
| Authentication | `/auth/*` — login, MFA, password, sessions |
| Students & Child ID | `/students/search`, `/students/lookup/{child_id}`, `/students/{id}` and sub-resources: identity, journey, enrolments, placement, attendance, academic, transcript.pdf, guardians, transfers, audit, consents, qr.svg, photo |
| Register | `/register` (12 views via `view=`), `/register/export` (`fmt=csv\|xlsx\|pdf`) |
| Admissions | `/admissions`, `/admissions/import`, `/admissions/import-template.csv`, `/admissions/{id}/submit\|resolve-duplicate\|approve\|decision\|reopen\|documents` |
| Structure | `/academic-years`, `/year-groups`, `/classes`, `/teachers`, `/progression-runs`, `/progression-decisions/{id}` |
| Attendance | `/attendance/codes`, `/attendance/classes/{id}/register`, `/attendance/overview\|report\|patterns` |
| Academic | `/subjects`, `/students/{id}/assessments\|examinations\|reports\|achievements`, `/reports/{id}/publish` |
| Guardians & support | `/guardians`, `/guardian-relationships/{id}`, `/students/{id}/support`, `/support-records/{id}`, `/students/{id}/support-plans` |
| Transfers & leaving | `/transfers`, `/transfers/{id}/submit\|review\|complete\|cancel\|end-placement\|package`, `/students/{id}/leave`, `/alumni` |
| Documents | `/documents`, `/students/{id}/documents`, `/documents/{id}/download\|delete` |
| Reporting | `/dashboard`, `/reports/summary`, `/reports/export`, `/reports/incomplete-records` |
| Assistant | `/assistant/capabilities`, `/assistant/query` |
| Administration | `/institutions`, `/institution-groups`, `/id-schemes`, `/users`, `/roles`, `/permissions`, `/role-assignments/{id}` |
| Identity | `/identity/scan`, `/identity/reconciliations`, `/identity/reconciliations/{id}/decide`, `/identity/merge` |
| Audit & governance | `/audit`, `/audit/verify`, `/governance/retention`, `/governance/dsr`, `/governance/dsr/{id}/subject-access-export`, `/governance/access-review` |
| System | `/health` (no authentication) |

## PCL Examination system integration

The examination system posts results to:

```http
POST /api/integrations/pcl-exam-system/results
{
  "results": [
    {"child_id": "PCL-00000017", "institution_code": "PCA", "qualification": "GCSE",
     "awarding_body": "PCL Examinations", "series": "Summer 2026", "subject_title": "Mathematics",
     "grade": "7", "points": null, "awarded_on": "2026-08-20", "external_reference": "PCLX-2026-4021-MA"}
  ]
}
→ {"results": [{"external_reference": "PCLX-2026-4021-MA", "status": "STORED", "id": "<uuid>"}]}
```

- Results are matched by **Child ID** and institution code, never by name. A retired Child ID
  resolves to the surviving record.
- Each row comes back as one of:
  - `STORED`
  - `UNMATCHED` — the Child ID or institution is unknown; nothing is created
  - `FORBIDDEN` — the caller lacks `academic.record` at that institution
  - `REJECTED` — with a `detail`
- `external_reference` makes the import idempotent: re-sending a row doesn't duplicate it.
- Use a dedicated service account that holds only `academic.record` at the participating schools.

The same import is available in **Academic Records › Examination results**.

## Examples

```bash
API=http://localhost:8000/api
TOKEN=$(curl -s $API/auth/login -H 'content-type: application/json' \
  -d '{"email":"registrar@ngp.pcl-demo.example","password":"Demo-Register-2026"}' | jq -r .access_token)

curl -s "$API/students/lookup/PCL-00000017" -H "Authorization: Bearer $TOKEN"
curl -s "$API/register?view=year_group&page_size=20" -H "Authorization: Bearer $TOKEN"
curl -s -o register.csv "$API/register/export?view=complete&fmt=csv&purpose=Census%20check" -H "Authorization: Bearer $TOKEN"
```
