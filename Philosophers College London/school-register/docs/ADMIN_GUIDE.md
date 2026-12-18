# Administrator guide

This guide is for system, network and school administrators, registrars, and data protection staff.
Every action described here is recorded in the audit log under the name of the person who took it.

## Roles

Access is the combination of a **role** and a **scope**. The scope can be:

- global
- an institution group, such as a network, authority, trust or partnership
- a single institution

A user can hold several assignments. For a pupil-level record, the user must hold the permission
for an institution where the child is, or was, enrolled.

| Role | Typical holder | What it covers |
|---|---|---|
| System Administrator | Platform owner | Everything, globally |
| Network Administrator | Trust or network office | Cross-school administration and reporting for the group |
| School Administrator | Headteacher, business manager | One school: users, structure, register, records |
| Registrar / Admissions Officer | School office | Admissions, register maintenance, contacts, transfers, leaving |
| Teacher | Class and subject teachers | Attendance and academic recording; recording is limited to pupils in their assigned classes |
| Learning Support Lead (SENCo) | SENCo | Educational support records and plans |
| Designated Safeguarding Lead | DSL | Safeguarding-administrative records, sensitive contact restrictions |
| Data Protection Officer | DPO | Audit, retention, data subject requests, aggregate statistics |
| Auditor (read-only) | Internal or external audit | Audit trail and statistics only — no pupil records |

**Administration › Roles & permissions** lists each role's permissions and marks sensitive ones.
Grant the narrowest scope that does the job. Review access each term in **Security & Audit ›
Access review**, and confirm or remove each account there.

## Setting up the network

1. **Administration › Institutions**: create each school, nursery, academy or college, then add
   campuses. Mark institutions outside the network as non-participating. Transfers to them produce
   a secure package instead of an in-system handover.
2. **Administration › Network hierarchy**: organise institutions into groups (network → authority
   → trust or partnership). Scoped roles follow this hierarchy.
3. **Administration › Child ID schemes**: the default scheme issues `PCL-00000001` and up. You can
   configure the prefix, digit count, separator and an optional Luhn check digit. A scheme cannot
   be changed to reissue or renumber existing IDs.
4. **Academic Years**: create the year and its terms, then mark it current.
5. **Year Groups & Classes**: create year groups and classes for the year, set capacities, and
   assign teachers.
6. **Administration › Users**: create accounts and assign roles with their scopes.

## The Child ID

- A Child ID is issued once, when an admission is approved for a child with no existing record.
  For data migration, `POST /api/students` registers a child directly. It needs `student.create`
  and `enrolment.manage`, and it runs the same duplicate check: a possible match is refused with
  `409` unless the caller confirms it is a different child and records why.
- It is never derived from the name or date of birth. It is never reused, and the database blocks
  any change to it.
- Lost or damaged records are never "re-registered". Search first: by Child ID, name, previous
  name, date of birth, admission number, school, year group or class.

### Duplicates and reconciliation

**Administration › Identity reconciliation › Scan** scores possible duplicate pairs. The score
uses name similarity, date of birth, previous names and identifiers, and each candidate shows why
it scored as it did. For each case an authorised person decides:

- **Not a duplicate** — the pair is closed and won't be raised again.
- **Merge B into A** — record A survives. Record B's Child ID is retired, kept as a legacy
  identifier and never reissued, and its history moves to A. Searching for the retired ID opens A
  with a notice.

Admissions run the same check automatically. A possible match must be resolved, either by linking
to the existing Child ID or by confirming a new child with a note, before the application can be
approved. Bulk import never creates a second Child ID for a child who already has one; matching
rows are held for review.

## Admissions (12 steps)

1. Application received
2. Child details captured
3. Guardian details captured
4. Supporting documents
5. Validation of required fields
6. Duplicate check against existing children
7. Reconcile with an existing Child ID, if found
8. Waiting list (if oversubscribed)
9. Decision by authorised staff
10. Child ID issued or linked
11. Enrolment and class placement
12. Welcome and record complete

For bulk admission, download the template from **Admissions › Bulk import**. Fill it in, then
upload it as CSV or XLSX. The results table shows, row by row, what was created, what was held
for duplicate review, and what was rejected and why.

## Progression between academic years

**Academic Years › New progression run** proposes an outcome for each pupil: promote,
repeat, accelerate, leave or hold. Individual outcomes can be adjusted before approval. A holder of
`progression.approve` (school or network administrator) approves the run, then applies it. Applying creates the new class memberships and
journey entries. It never overwrites the previous year, which remains viewable from the profile
timeline.

Mid-year moves between classes use **Change placement** on the student profile.

## Transfers (10 steps)

1. Transfer initiated by the sending school
2. Purpose and record categories stated
3. Request submitted
4. Receiving school notified
5. Receiving school reviews a limited preview
6. Approved (or rejected) by authorised staff
7. Year group and class allocated
8. Sending enrolment closed; history preserved
9. Receiving enrolment opened under the same Child ID
10. Transfer logged; secure package for out-of-network moves

A transfer package contains only the record categories chosen at step 2. Downloading it requires
a stated purpose and is logged. Packages fall under the retention schedule (one year).

## Leaving and alumni

**Record leaving** on the profile captures the leaving date, reason and destination. Leavers move
to the historical register. Pupils who complete their education at the network's final school
join the alumni register. Former pupils keep their Child ID and their full record, and the record
remains readable within each role's scope.

## Attendance codes

The default codes follow common practice in England. Schools can add their own codes in the API
(`POST /api/attendance/codes`). Each code maps to a statistical category that decides whether it
counts as present and whether it counts as a possible session.

| Code | Meaning | Category |
|---|---|---|
| `/` | Present | Present |
| `L` | Late (before registers closed) | Late (present) |
| `U` | Late (after registers closed) | Unauthorised absence |
| `ED` | Early departure (authorised) | Present |
| `B` `V` `P` | Off-site education, educational visit, approved sport | Approved educational activity |
| `RL` | Remote learning (approved) | Remote |
| `M` `I` `C` `R` `E` | Medical, illness, exceptional, religious observance, suspended/excluded | Authorised absence |
| `G` `O` `N` | Unauthorised holiday, other, reason not yet provided | Unauthorised absence |
| `X` `#` | Not required to attend, planned closure | Not counted |

**Attendance › Patterns for review** lists pupils with at least 20 possible sessions whose
attendance is below the 90% review threshold, together with notes on the codes behind it, for a
member of staff to look at. It is a prompt for a human conversation, not a judgement about a child
or family.

## Exports

Every register or report export asks for a purpose of at least five characters. The export, its
filters and the purpose are written to the audit log.

General statistics (**Reports & Analytics**) contain counts only. With *Suppress small numbers*
turned on, counts below the small-cell threshold are hidden. `analytics/export_aggregates.py`
produces the same anonymised aggregates as CSV files.

## Accounts and security

- Locked accounts can be unlocked from **Administration › Users**. An account locks after five
  failed sign-ins, for 15 minutes.
- Users set up MFA in **Security & Audit › Account**. With `ENFORCE_MFA=true`, administrator and
  DSL roles must enrol before they can work.
- Deactivate leavers promptly. Accounts are never deleted, so their audit history stays readable.

## Governance

See [DATA_PROTECTION.md](DATA_PROTECTION.md) for data subject requests, the retention schedule
and the breach procedure.
