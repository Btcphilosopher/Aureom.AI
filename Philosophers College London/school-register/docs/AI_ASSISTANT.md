# Administrative assistant

The assistant is an optional helper for office staff. It **finds, summarises and flags**. It
never decides, and it never changes a record.

## What it can do

| Capability | Example request |
|---|---|
| Find records | `find Amelia Hart` |
| Summarise a child's educational timeline | `summarise PCL-00000001` |
| Identify missing administrative fields | `missing fields` |
| Detect possible duplicate registrations | `find duplicates` |
| Anonymised statistical summary | `statistics summary` |
| Draft an administrative report | `draft termly report` |
| Identify incomplete enrolment records | `incomplete enrolments` |
| Highlight unusual attendance-data patterns for review | `attendance patterns` |

Results link to the records concerned. A suggestion, such as a possible duplicate pair, is
something for an authorised person to act on through the normal, audited workflow.

## What it will not do

The assistant refuses requests to do any of the following, and says what the right workflow is
instead:

- change a child's permanent identity
- merge identity records
- decide whether a child should be admitted
- make safeguarding determinations
- diagnose a child
- change academic grades
- approve transfers
- delete historical records

These refusals are enforced in code (`app/services/assistant.py`, `PROHIBITED`) and tested
(`tests/test_exports_assistant_governance.py`). The assistant has no write access at all, so
nothing in a request can make it change data.

## Access and audit

- The assistant sees only what the signed-in user can see. Every capability reuses the same scope
  checks as the rest of the API, and it needs the `ai.use` permission.
- Every request is written to the audit log with actor type `AI`, under the user's name.
- The interface shows the prohibited actions alongside the capabilities.

## Optional language-model drafting

All capabilities work locally and deterministically, with no external service. Optionally, a
language model can make drafted narrative text read more smoothly — the timeline summary and the
administrative report:

```bash
pip install -r requirements-llm.txt
export AI_LLM_PROVIDER=anthropic
export ANTHROPIC_API_KEY=...          # from your organisation's account; never commit it
# AI_LLM_MODEL defaults to claude-opus-5-5
```

When it is enabled:

- **Only pseudonymised, minimised content is sent.**
  - Timeline summaries send only, for each year: the academic year, school, year group, class,
    status and attendance percentage, plus event types with their month. The child is referred to
    as "Child A".
  - Draft reports send aggregate figures only.
  - The child's name, Child ID, date of birth, contact details, guardians, and support or
    safeguarding content are never sent.
- The model is instructed to use only the facts provided. It must not speculate about children or
  families, and must not infer needs, diagnoses or safeguarding concerns.
- If the provider is unreachable, refuses, or returns an error, the assistant falls back to its
  local text. Responses that used the model are marked `llm_used`.

Enabling it makes the provider a data processor. Complete your DPIA and processor agreement first
(see [DATA_PROTECTION.md](DATA_PROTECTION.md)).
