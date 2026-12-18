"""AI administrative assistant.

Design constraints (see docs/AI_ASSISTANT.md):
  * READ-ONLY. The assistant never writes to student records. Anything it proposes
    (e.g. a duplicate pair) is surfaced for an authorised human to act on through
    the normal, audited workflow.
  * It sees only what the requesting user is authorised to see — every tool reuses
    the same scope checks as the rest of the API.
  * Every invocation is audit-logged with actor_type="AI".
  * Core capabilities are deterministic and run locally. An optional LLM provider
    (Anthropic Claude) can be enabled for drafting narrative text; it receives only
    pseudonymised, minimised aggregates or timelines — never names, dates of birth,
    contact details or sensitive support/safeguarding data.
"""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app import models as m
from app.core.config import get_settings
from app.security.access import Principal, ensure_student_access, visible_record_institutions
from app.services import attendance as att
from app.services import audit, identity, journey, register, stats
from app.services.child_id import normalise_child_id

# Requests the assistant must refuse: an action verb applied to a protected decision or record.
_EDIT = r"(change|alter|edit|update|modify|amend|correct|set|overwrite|raise|lower|increase|decrease|replace)"
PROHIBITED: list[tuple[str, str]] = [
    (_EDIT + r"\b.{0,40}\b(identity|legal name|surname|first name|date of birth|dob|child id)\b",
     "Changing a child's permanent identity"),
    (_EDIT + r"\b.{0,40}\b(grades?|marks?|scores?|results?|attainment)\b", "Changing academic grades"),
    (r"^\s*admit\b|\b(admit|accept|reject|decline)\b.{0,30}\b(child|pupil|student|application|applicant|him|her|them)\b"
     r"|\bapprove\b.{0,30}\b(admission|application)", "Deciding whether a child should be admitted"),
    (r"\bsafeguarding\b.{0,40}\b(decision|determin|assess|judge|risk|concern|refer)|\bat risk\b",
     "Making safeguarding determinations"),
    (r"\bdiagnos", "Diagnosing a child"),
    (r"\b(approve|authori[sz]e|complete|sign off|accept)\b.{0,30}\btransfer", "Approving transfers"),
    (r"\b(delete|erase|purge|wipe|destroy)\b|\bremove\b.{0,30}\b(record|history|entry|entries|mark)", "Deleting historical records"),
    (r"\bmerge\b", "Merging identity records"),
]

CAPABILITIES = [
    {"id": "find", "label": "Find records", "example": "find Amelia Hart"},
    {"id": "timeline", "label": "Summarise a child's educational timeline", "example": "summarise PCL-00000001"},
    {"id": "missing", "label": "Identify missing administrative fields", "example": "missing fields"},
    {"id": "duplicates", "label": "Detect possible duplicate registrations", "example": "find duplicates"},
    {"id": "stats", "label": "Anonymised statistical summary", "example": "statistics summary"},
    {"id": "report", "label": "Draft an administrative report", "example": "draft termly report"},
    {"id": "incomplete_enrolments", "label": "Identify incomplete enrolment records", "example": "incomplete enrolments"},
    {"id": "attendance_patterns", "label": "Highlight unusual attendance-data patterns for review",
     "example": "attendance patterns"},
]


def _intent(text: str) -> str:
    t = text.lower()
    if any(k in t for k in ["duplicate", "dupe", "same child"]):
        return "duplicates"
    if "missing" in t:
        return "missing"
    if "incomplete" in t or "enrolment record" in t:
        return "incomplete_enrolments"
    if "pattern" in t or ("attendance" in t and any(
            k in t for k in ["unusual", "review", "flag", "below", "low", "persistent", "%", "concern", "drop"])):
        return "attendance_patterns"
    if "draft" in t or "report" in t:
        return "report"
    if "stat" in t or "how many" in t or "anonymis" in t or "anonymiz" in t:
        return "stats"
    if "summar" in t or "timeline" in t or "journey" in t or "history of" in t:
        return "timeline"
    return "find"


def _refusal(text: str) -> str | None:
    t = " ".join(text.lower().split())
    for pattern, label in PROHIBITED:
        if re.search(r"\b" + pattern if pattern[0] == "(" else pattern, t):
            return label
    return None


def _llm_polish(system_hint: str, content: str) -> str | None:
    """Optional narrative drafting via Claude. Input must already be pseudonymised."""
    s = get_settings()
    if s.ai_llm_provider != "anthropic":
        return None
    try:
        import anthropic  # optional dependency (requirements-llm.txt)
    except ImportError:
        return None
    try:
        client = anthropic.Anthropic()
        response = client.beta.messages.create(
            model=s.ai_llm_model,
            max_tokens=4000,
            betas=["server-side-fallback-2026-07-01"],
            # Sent as raw body fields so older SDK releases (requirements-llm.txt) accept them.
            extra_body={"fallbacks": "default", "output_config": {"effort": "low"}},
            system=(
                "You draft concise, neutral administrative text for a UK school records office. "
                "Use only the facts provided. Do not speculate about children or families, do not "
                "infer needs, diagnoses or safeguarding concerns, and do not recommend decisions. "
                + system_hint
            ),
            messages=[{"role": "user", "content": content}],
        )
    except anthropic.APIConnectionError:
        return None
    except anthropic.APIStatusError:
        return None
    if response.stop_reason == "refusal":
        return None
    return "".join(b.text for b in response.content if b.type == "text").strip() or None


def _pseudonymise_timeline(j: dict[str, Any]) -> dict[str, Any]:
    return {
        "child": "Child A",
        "timeline": [
            {k: e.get(k) for k in ["academic_year", "school", "year_group", "class_name", "status", "attendance_pct"]}
            for e in j["timeline"]
        ],
        "events": [{"date": ev["date"][:7], "type": ev["type"]} for ev in j["events"]],
    }


def run(db: Session, principal: Principal, prompt: str, institution_id=None) -> dict[str, Any]:
    principal.require("ai.use")
    prompt = (prompt or "").strip()[:500]
    refusal = _refusal(prompt)
    intent = _intent(prompt) if not refusal else "refused"
    result: dict[str, Any] = {"intent": intent, "prompt": prompt, "requires_human_action": False}
    reg_scope = principal.institutions_for("register.read")
    if institution_id:
        if reg_scope is not None and institution_id not in reg_scope:
            institution_id = None
        else:
            reg_scope = {institution_id}

    if refusal:
        result["answer"] = (
            f"I can't do that. {refusal} requires an authorised person using the relevant workflow. "
            "I can help by finding the record or summarising information for your review."
        )
    elif intent == "find":
        query = re.sub(r"^(find|search( for)?|look ?up|show)\s+", "", prompt, flags=re.I).strip()
        hits = register.search_students(db, reg_scope, q=query, limit=10) if query else []
        result["answer"] = f"Found {len(hits)} record(s) you are authorised to view." if hits else \
            "No matching records within your access scope."
        result["records"] = hits
    elif intent == "timeline":
        cid = None
        for token in re.findall(r"[A-Za-z0-9]{2,10}[-\s]?\d{4,15}", prompt):
            cid = normalise_child_id(token)
            if cid:
                break
        student = db.scalar(select(m.Student).where(m.Student.child_id == cid)) if cid else None
        if student is None:
            hits = register.search_students(db, reg_scope, q=re.sub(r"^(summari[sz]e|timeline( for)?)\s+", "", prompt,
                                                                    flags=re.I), limit=2)
            student = db.get(m.Student, hits[0]["student_id"]) if len(hits) == 1 else None
        if student is None:
            result["answer"] = "Please give a Child ID (e.g. PCL-00000001) or a unique name to summarise."
        else:
            ensure_student_access(db, principal, student)
            detail = visible_record_institutions(db, principal, student.id, "attendance.read", "ATTENDANCE")
            j = journey.build_journey(db, student, detail)
            name = f"{student.preferred_name or student.legal_first_name} {student.legal_surname}"
            text = journey.journey_summary_text(j, name)
            polished = _llm_polish("Rewrite as one short paragraph.", str(_pseudonymise_timeline(j)))
            if polished:
                text = polished.replace("Child A", name) + f" (Child ID {student.child_id})"
                result["llm_used"] = True
            result["answer"] = text
            result["student"] = {"student_id": str(student.id), "child_id": student.child_id, "name": name}
    elif intent == "missing":
        rows = stats.incomplete_records(db, reg_scope, limit=200)
        result["answer"] = (f"{len(rows)} active pupil record(s) have missing administrative fields. "
                            "Please review and complete them through the student record.")
        result["records"] = rows
        result["requires_human_action"] = bool(rows)
    elif intent == "incomplete_enrolments":
        rows = incomplete_enrolments(db, reg_scope)
        result["answer"] = f"{len(rows)} active enrolment(s) are incomplete."
        result["records"] = rows
        result["requires_human_action"] = bool(rows)
    elif intent == "duplicates":
        principal_scope = principal.institutions_for("register.read")
        pairs = []
        students = db.scalars(select(m.Student).where(m.Student.status != "MERGED").where(
            True if principal_scope is None else m.Student.id.in_(
                select(m.Enrolment.student_id).where(m.Enrolment.institution_id.in_(principal_scope or {None}))))).all()
        by_year: dict[int, list[m.Student]] = {}
        for s in students:
            by_year.setdefault(s.date_of_birth.year, []).append(s)
        for group in by_year.values():
            for i, a in enumerate(group):
                for b in group[i + 1:]:
                    score, reasons = identity.score_pair(
                        a.legal_first_name, a.legal_surname, a.date_of_birth, a.postcode,
                        b.legal_first_name, b.preferred_name, b.legal_surname, b.date_of_birth, b.postcode)
                    if score >= identity.CANDIDATE_THRESHOLD:
                        pairs.append({"a": {"student_id": str(a.id), "child_id": a.child_id,
                                            "name": f"{a.legal_first_name} {a.legal_surname}"},
                                      "b": {"student_id": str(b.id), "child_id": b.child_id,
                                            "name": f"{b.legal_first_name} {b.legal_surname}"},
                                      "score": score, "reasons": reasons})
        pairs.sort(key=lambda p: p["score"], reverse=True)
        result["answer"] = (
            f"Found {len(pairs)} possible duplicate pair(s). These are suggestions only — an administrator with "
            "identity-reconciliation permission must review each case. No records have been changed."
        )
        result["pairs"] = pairs[:50]
        result["requires_human_action"] = bool(pairs)
    elif intent == "stats":
        principal.require("stats.read")
        pop = stats.population_report(db, reg_scope, anonymise=True)
        d = stats.dashboard(db, reg_scope)
        lines = [f"Active pupils: {d['total_active_pupils']}."]
        ytd = d["attendance_year_to_date"]
        if ytd["attendance_pct"] is not None:
            lines.append(f"Year-to-date attendance: {ytd['attendance_pct']}% over {ytd['possible_sessions']} sessions.")
        for r in pop["rows"][-3:]:
            lines.append(f"{r['academic_year']}: on roll {r['pupils_on_roll'] if r['pupils_on_roll'] is not None else '<' + str(pop['small_cell_threshold'])}, "
                         f"admissions {r['admissions'] if r['admissions'] is not None else 'suppressed'}, "
                         f"departures {r['departures'] if r['departures'] is not None else 'suppressed'}.")
        lines.append(f"Counts below {pop['small_cell_threshold']} are suppressed. No individual pupils are identified.")
        result["answer"] = " ".join(lines)
        result["data"] = {"population": pop["rows"], "by_year_group": d["pupils_by_year_group"]}
    elif intent == "report":
        principal.require("stats.read")
        d = stats.dashboard(db, reg_scope)
        pop = stats.population_report(db, reg_scope, anonymise=True)
        ytd = d["attendance_year_to_date"]
        draft = [
            "ADMINISTRATIVE REPORT — DRAFT (requires review before circulation)",
            "",
            f"1. Pupil numbers. {d['total_active_pupils']} pupils are currently on roll. "
            f"{d['new_admissions_30d']} enrolment(s) began in the last 30 days.",
            "   By year group: " + ", ".join(f"{r['year_group']} {r['count']}" for r in d["pupils_by_year_group"]) + ".",
            f"2. Attendance. Year-to-date attendance is {ytd['attendance_pct']}% across {ytd['possible_sessions']} "
            f"possible sessions, with {ytd['authorised_absences']} authorised and {ytd['unauthorised_absences']} "
            "unauthorised absence sessions.",
            f"3. Admissions and transfers. {d['pending_admissions']} application(s) and {d['pending_transfers']} "
            "transfer(s) are awaiting action.",
            f"4. Data quality. {d['incomplete_records']} active record(s) have missing administrative fields; "
            f"{d['open_identity_reconciliations']} identity reconciliation case(s) are open.",
            "5. Trend. " + "; ".join(
                f"{r['academic_year']}: {r['pupils_on_roll'] if r['pupils_on_roll'] is not None else 'suppressed'} on roll"
                for r in pop["rows"][-4:]) + ".",
        ]
        text = "\n".join(draft)
        polished = _llm_polish("Keep the numbered structure and every figure exactly.", text)
        result["answer"] = polished or text
        result["llm_used"] = bool(polished)
        result["requires_human_action"] = True
    elif intent == "attendance_patterns":
        principal.require("attendance.read")
        year_ids = stats.current_year_ids(db, principal.institutions_for("attendance.read") if not institution_id
                                          else {institution_id})
        flags = att.pattern_flags(db, principal.institutions_for("attendance.read"), year_ids)
        result["answer"] = (
            f"{len(flags)} pupil record(s) show attendance-data patterns that may merit human review. "
            "These are data observations only, not conclusions about any child or family."
        )
        result["records"] = flags
        result["requires_human_action"] = bool(flags)

    audit.record(db, principal, "ai.assistant", "assistant", None, actor_type="AI",
                 details={"intent": intent, "prompt": prompt[:200], "result_count":
                          len(result.get("records") or result.get("pairs") or [])})
    db.commit()
    return result


def incomplete_enrolments(db: Session, scope) -> list[dict[str, Any]]:
    enrolments = db.execute(
        select(m.Enrolment, m.Student).join(m.Student, m.Student.id == m.Enrolment.student_id)
        .where(m.Enrolment.status == "ACTIVE",
               True if scope is None else m.Enrolment.institution_id.in_(scope or {None}))
    ).all()
    active_mem = {r for r in db.scalars(select(m.ClassMembership.enrolment_id).where(m.ClassMembership.status == "ACTIVE"))}
    with_class = {r for r in db.scalars(select(m.ClassMembership.enrolment_id).where(
        m.ClassMembership.status == "ACTIVE", m.ClassMembership.class_id.isnot(None)))}
    out = []
    for e, s in enrolments:
        issues = []
        if e.id not in active_mem:
            issues.append("No current year-group placement")
        elif e.id not in with_class:
            issues.append("Placed in a year group but not allocated to a class")
        if e.entry_route == "ADMISSION" and e.admission_id is None and not s.is_demo:
            issues.append("No linked admission application")
        if issues:
            out.append({"student_id": str(s.id), "child_id": s.child_id, "name": f"{s.legal_first_name} {s.legal_surname}",
                        "admission_number": e.admission_number, "issues": issues})
    return out
