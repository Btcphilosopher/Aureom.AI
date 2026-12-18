# Data protection (UK GDPR and the Data Protection Act 2018)

This system holds personal data about children, their families and staff. It includes special
category data, such as health and educational support information, and safeguarding-administrative
information. The software provides the controls below. Each school or trust, as controller,
remains responsible for its own lawful basis, privacy notices, DPIA, records of processing, and
contracts with processors.

> Nothing in this document is legal advice. Confirm retention periods and procedures with your Data
> Protection Officer and against current statutory guidance.

## Principles in practice

| Principle | How the system supports it |
|---|---|
| Lawfulness and transparency | The purpose is recorded with every export, download and transfer package. Consents are recorded with their history on the student profile |
| Purpose limitation | Transfer packages contain only the record categories chosen at initiation. General statistics are aggregate-only |
| Data minimisation | Roles carry only the permissions they need. Sensitive records sit behind separate permissions. The assistant sends no names, dates of birth or contact details to any external model |
| Accuracy | Identity corrections keep their history. Duplicate detection and reconciliation are reviewed by people. Incomplete records are listed in **Reports › Data quality** |
| Storage limitation | Configurable retention schedule with a review list (below) |
| Integrity and confidentiality | Encryption at rest, RBAC, MFA, and a tamper-evident audit log (see [SECURITY.md](SECURITY.md)) |
| Accountability | The audit log records who did what, when and why. Access reviews are recorded |

## Data subject requests

Requests are logged in **Security & Audit › Data subject requests**:

- **Types:** access, rectification, erasure, restriction, objection, portability.
- **Due date:** set to 30 days from receipt. Change it if you extend the deadline (status
  `EXTENDED`), and record the reason.
- **Status flow:** received → verifying → in progress → completed, refused or extended.
- **Identity verification** is recorded on the request. Do not disclose anything before it is
  complete.

**Subject access.** *Export* produces everything held about the child: identity, enrolments, the
journey, attendance and academic records, guardian relationships, support records and consents.
It includes sensitive notes **so that the DPO can review them**. The DPO must remove information
about third parties, and anything that may be withheld under the DPA 2018 exemptions (for example
where disclosure could cause serious harm), before anything is released. The export itself is
audit-logged.

**Erasure and rectification.** The permanent Child ID and the minimal identity index are
retained, so that the ID is never reissued and the longitudinal record can be linked. Correct
other details through the identity edit, which keeps a history. Erasure of records outside the
statutory educational record is handled through the retention actions below, and the decision is
recorded on the request.

## Retention schedule

The schedule is configurable in the database and seeded with the defaults below. **Security &
Audit › Retention** lists records that are due for action. The system never deletes records on
its own: a person reviews each item and acts.

| Record | From | Period | Action |
|---|---|---|---|
| Permanent Child ID and minimal identity index | — | Indefinite | Retain |
| Core educational record (enrolments, placements, results) | Date of birth | 25 years | Review |
| Educational support records and plans | Date of birth | 25 years | Review |
| Safeguarding-administrative records | Date of birth | 25 years | Review — never destroyed while an enquiry is open |
| Session-level attendance marks | End of academic year | 3 years | Anonymise; aggregates stay in the record |
| Ended parent/guardian contact details | End of relationship | 6 years | Review |
| Unsuccessful admission applications | Decision date | 1 year | Delete |
| Generated transfer packages | Transfer date | 1 year | Delete |
| Alumni contact details (consent-based) | Consent withdrawn | Immediately | Delete |
| Audit trail | Event date | 7 years | Review |

## Safeguarding and support records

The system stores **administrative** records only: that a record exists, who is responsible,
dates, plans, and professionally recorded decisions. It does not make, suggest or infer
safeguarding determinations or diagnoses. The assistant is barred from doing so (see
[AI_ASSISTANT.md](AI_ASSISTANT.md)). Access needs the specific `support.*` or `safeguarding.*`
permission at the child's institution. Each read is audited, and the narrative fields are
encrypted.

## International transfers and processors

By default no data leaves your infrastructure. The optional language-model drafting feature
(`AI_LLM_PROVIDER=anthropic`) sends only pseudonymised, minimised text to the provider. Assess it
in your DPIA, with a processor agreement, before enabling it.

## Personal data breach procedure

A personal data breach is a breach of security that leads to the accidental or unlawful
destruction, loss, alteration, unauthorised disclosure of, or access to, personal data.

1. **Contain (immediately).**
   - Disable affected accounts (**Administration › Users**) and end their sessions.
   - Rotate `SECRET_KEY` to sign everyone out if credentials may be compromised.
   - Isolate affected hosts.
   - Preserve logs. Do not delete or "clean up" records.
2. **Report internally (same day).** Inform the DPO and the headteacher or trust lead. Start a
   breach log entry: what happened, when it was discovered, the data and people affected, and the
   actions taken.
3. **Assess.**
   - Use **Security & Audit › Audit log** to establish exactly which records were accessed or
     exported, by whom and when.
   - Filter by user, date and action. Exports are `export.register` and `export.aggregate`;
     downloads are `document.download` and `dsr.subject_access_export`; record reads are
     `student.view`, `support.view` and `guardian.sensitive_view`.
   - Run **Verify chain** to confirm the log itself has not been altered.
4. **Notify the ICO within 72 hours** of becoming aware, unless the breach is unlikely to result
   in a risk to individuals' rights and freedoms. If the full facts are not yet known, report
   what is known and follow up.
5. **Notify the people affected without undue delay** when the risk to them is high. For
   children, notify their parents or carers as appropriate. Coordinate with the DSL where a
   disclosure could affect a child's safety.
6. **Recover.** If data was lost or altered, restore from backup into a new database (see
   [INSTALLATION.md](INSTALLATION.md#4-backup-and-restore)). Verify the restore, then repoint the
   application.
7. **Review.** Record the root cause and the lessons learned, update controls, and record the
   breach in the breach register, whether or not it was reported to the ICO.
