"""Duplicate detection and identity reconciliation.

Matching is deliberately conservative and explainable: every candidate carries the
reasons it scored as it did. The system never merges or creates identities on its
own — an authorised administrator must decide.
"""
from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import and_, extract, func, or_, select, update
from sqlalchemy.orm import Session

from app import models as m
from app.services import audit
from app.services.common import bad_request, conflict

CANDIDATE_THRESHOLD = 0.72


def normalise_name(value: str | None) -> str:
    if not value:
        return ""
    value = unicodedata.normalize("NFKD", value)
    value = "".join(c for c in value if not unicodedata.combining(c))
    return re.sub(r"[^a-z]", "", value.lower())


def jaro_winkler(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    window = max(len(a), len(b)) // 2 - 1
    a_flags, b_flags = [False] * len(a), [False] * len(b)
    matches = 0
    for i, ca in enumerate(a):
        lo, hi = max(0, i - window), min(i + window + 1, len(b))
        for j in range(lo, hi):
            if not b_flags[j] and b[j] == ca:
                a_flags[i] = b_flags[j] = True
                matches += 1
                break
    if not matches:
        return 0.0
    transpositions, k = 0, 0
    for i, ca in enumerate(a):
        if a_flags[i]:
            while not b_flags[k]:
                k += 1
            if ca != b[k]:
                transpositions += 1
            k += 1
    t = transpositions / 2
    jaro = (matches / len(a) + matches / len(b) + (matches - t) / matches) / 3
    prefix = 0
    for ca, cb in zip(a[:4], b[:4], strict=False):
        if ca != cb:
            break
        prefix += 1
    return jaro + prefix * 0.1 * (1 - jaro)


def _swapped(d: date) -> date | None:
    if d.day <= 12 and d.day != d.month:
        try:
            return date(d.year, d.day, d.month)
        except ValueError:
            return None
    return None


def score_pair(
    first: str, surname: str, dob: date, postcode: str | None,
    s_first: str, s_preferred: str | None, s_surname: str, s_dob: date, s_postcode: str | None,
    previous_surnames: list[str] | None = None,
) -> tuple[float, list[str]]:
    reasons: list[str] = []
    score = 0.0
    if dob == s_dob:
        score += 0.40
        reasons.append("Same date of birth")
    elif _swapped(dob) == s_dob:
        score += 0.25
        reasons.append("Date of birth matches with day/month transposed")
    elif dob.year == s_dob.year and abs((dob - s_dob).days) <= 31:
        score += 0.10
        reasons.append("Date of birth within one month")

    f1 = normalise_name(first)
    fs = max(jaro_winkler(f1, normalise_name(s_first)), jaro_winkler(f1, normalise_name(s_preferred)))
    sn = normalise_name(surname)
    ss = jaro_winkler(sn, normalise_name(s_surname))
    for prev in previous_surnames or []:
        alt = jaro_winkler(sn, normalise_name(prev))
        if alt > ss:
            ss = alt
            if alt > 0.92:
                reasons.append(f"Surname matches a previous name ({prev})")
    score += 0.28 * fs + 0.27 * ss
    if fs > 0.92:
        reasons.append("First/preferred name match" if fs == 1.0 else "First name very similar")
    if ss > 0.92 and not any("previous name" in r for r in reasons):
        reasons.append("Surname match" if ss == 1.0 else "Surname very similar")
    if postcode and s_postcode and postcode.replace(" ", "").upper() == s_postcode.replace(" ", "").upper():
        score += 0.05
        reasons.append("Same postcode")
    return round(min(score, 1.0), 3), reasons


def find_candidates(
    db: Session, first: str, surname: str, dob: date, postcode: str | None = None,
    exclude_student_id: uuid.UUID | None = None, limit: int = 10,
) -> list[dict[str, Any]]:
    conditions = [m.Student.date_of_birth == dob, and_(
        extract("year", m.Student.date_of_birth) == dob.year,
        func.lower(func.substr(m.Student.legal_surname, 1, 3)) == surname.lower()[:3],
    )]
    swapped = _swapped(dob)
    if swapped:
        conditions.append(m.Student.date_of_birth == swapped)
    q = select(m.Student).where(or_(*conditions), m.Student.status != "MERGED")
    if exclude_student_id:
        q = q.where(m.Student.id != exclude_student_id)
    students = db.scalars(q.limit(500)).all()
    if not students:
        return []
    ids = [s.id for s in students]
    prev_names: dict[uuid.UUID, list[str]] = {}
    for sid, old in db.execute(
        select(m.StudentIdentityHistory.student_id, m.StudentIdentityHistory.old_value).where(
            m.StudentIdentityHistory.student_id.in_(ids),
            m.StudentIdentityHistory.field_name == "legal_surname",
        )
    ):
        if old:
            prev_names.setdefault(sid, []).append(old)
    out = []
    for s in students:
        score, reasons = score_pair(
            first, surname, dob, postcode, s.legal_first_name, s.preferred_name, s.legal_surname,
            s.date_of_birth, s.postcode, prev_names.get(s.id),
        )
        if score >= CANDIDATE_THRESHOLD:
            out.append({
                "student_id": str(s.id), "child_id": s.child_id,
                "name": f"{s.legal_first_name} {s.legal_surname}", "date_of_birth": s.date_of_birth.isoformat(),
                "status": s.status, "score": score, "reasons": reasons,
            })
    out.sort(key=lambda c: c["score"], reverse=True)
    return out[:limit]


def scan_for_duplicates(db: Session, principal, institution_ids: set[uuid.UUID] | None, source: str = "SCAN") -> int:
    """Pairwise scan of students (within scope) for likely duplicates; opens reconciliation cases."""
    q = select(m.Student).where(m.Student.status != "MERGED")
    if institution_ids is not None:
        q = q.where(m.Student.id.in_(select(m.Enrolment.student_id).where(m.Enrolment.institution_id.in_(institution_ids))))
    students = db.scalars(q).all()
    existing = {
        frozenset((a, b))
        for a, b in db.execute(
            select(m.IdentityReconciliation.primary_student_id, m.IdentityReconciliation.candidate_student_id)
        )
    }
    opened = 0
    by_year: dict[int, list[m.Student]] = {}
    for s in students:
        by_year.setdefault(s.date_of_birth.year, []).append(s)
    for group in by_year.values():
        for i, a in enumerate(group):
            for b in group[i + 1:]:
                score, reasons = score_pair(
                    a.legal_first_name, a.legal_surname, a.date_of_birth, a.postcode,
                    b.legal_first_name, b.preferred_name, b.legal_surname, b.date_of_birth, b.postcode,
                )
                if score >= CANDIDATE_THRESHOLD and frozenset((a.id, b.id)) not in existing:
                    older, newer = sorted([a, b], key=lambda s: s.created_at)
                    db.add(m.IdentityReconciliation(
                        primary_student_id=older.id, candidate_student_id=newer.id, score=score,
                        reasons=reasons, source=source,
                    ))
                    existing.add(frozenset((a.id, b.id)))
                    opened += 1
    if opened:
        audit.record(db, principal, "identity.scan", "identity_reconciliation", details={"opened": opened, "source": source})
    return opened


# Tables whose student_id column is re-pointed on merge.
_REPOINT = [
    m.Enrolment, m.ClassMembership, m.AttendanceRecord, m.StudentSubject, m.AssessmentRecord, m.ExaminationResult,
    m.AcademicReport, m.Achievement, m.EducationalSupportRecord, m.SupportPlan, m.SchoolTransfer, m.LeavingRecord,
    m.StudentDocument, m.ConsentRecord, m.StudentIdentifier, m.ProgressionDecision,
]


def merge_students(db: Session, principal, primary: m.Student, duplicate: m.Student, reason: str) -> m.Student:
    """Merge `duplicate` into `primary`. The duplicate's Child ID is retired (kept as LEGACY), never reissued."""
    if primary.id == duplicate.id:
        raise bad_request("Cannot merge a record into itself")
    if duplicate.status == "MERGED" or primary.status == "MERGED":
        raise conflict("One of these records has already been merged")
    active = db.scalars(
        select(m.Enrolment).where(
            m.Enrolment.student_id.in_([primary.id, duplicate.id]),
            m.Enrolment.status == "ACTIVE", m.Enrolment.enrolment_type == "MAIN",
        )
    ).all()
    if len(active) > 1:
        raise conflict("Both records have an active main enrolment. End one enrolment before merging.")
    alumni_conflict = db.scalar(
        select(func.count()).select_from(m.AlumniRecord).where(
            m.AlumniRecord.student_id == duplicate.id,
            m.AlumniRecord.institution_id.in_(
                select(m.AlumniRecord.institution_id).where(m.AlumniRecord.student_id == primary.id)
            ),
        )
    )
    if alumni_conflict:
        raise conflict("Both records hold an alumni entry for the same school; resolve manually before merging.")

    for model in _REPOINT:
        db.execute(update(model).where(model.student_id == duplicate.id).values(student_id=primary.id))
    db.execute(update(m.AlumniRecord).where(m.AlumniRecord.student_id == duplicate.id).values(student_id=primary.id))
    # Guardian links: move unless the same adult is already actively linked to the primary.
    primary_guardians = set(db.scalars(
        select(m.StudentGuardianRelationship.guardian_id).where(
            m.StudentGuardianRelationship.student_id == primary.id, m.StudentGuardianRelationship.valid_to.is_(None)
        )
    ))
    for rel in db.scalars(select(m.StudentGuardianRelationship).where(m.StudentGuardianRelationship.student_id == duplicate.id)):
        if rel.valid_to is None and rel.guardian_id in primary_guardians:
            rel.valid_to = date.today()
            rel.end_reason = "Duplicate link closed during identity merge"
        rel.student_id = primary.id

    db.execute(
        update(m.StudentIdentifier)
        .where(m.StudentIdentifier.identifier_type == "CHILD_ID", m.StudentIdentifier.value == duplicate.child_id)
        .values(identifier_type="LEGACY", is_active=False, note=f"Retired: merged into {primary.child_id}")
    )
    # Retired IDs remain globally reserved through students.child_id on the merged row.
    duplicate.status = "MERGED"
    duplicate.merged_into_id = primary.id
    if duplicate.original_registration_date < primary.original_registration_date:
        db.add(m.StudentIdentityHistory(
            student_id=primary.id, field_name="original_registration_date",
            old_value=primary.original_registration_date.isoformat(),
            new_value=duplicate.original_registration_date.isoformat(), change_type="MERGE",
            reason=f"Earlier registration inherited from merged record {duplicate.child_id}",
            changed_by_id=principal.id if principal else None,
        ))
        primary.original_registration_date = duplicate.original_registration_date
    db.add(m.StudentIdentityHistory(
        student_id=primary.id, field_name="merge", old_value=duplicate.child_id, new_value=primary.child_id,
        change_type="MERGE", reason=reason, changed_by_id=principal.id if principal else None,
    ))
    db.add(m.StudentIdentityHistory(
        student_id=duplicate.id, field_name="status", old_value="ACTIVE", new_value="MERGED",
        change_type="MERGE", reason=reason, changed_by_id=principal.id if principal else None,
    ))
    if db.scalar(select(func.count()).select_from(m.Enrolment).where(
        m.Enrolment.student_id == primary.id, m.Enrolment.status == "ACTIVE"
    )):
        primary.status = "ACTIVE"
    db.flush()
    audit.record(
        db, principal, "identity.merge", "student", primary.id, student_id=primary.id,
        details={"merged_child_id": duplicate.child_id, "retained_child_id": primary.child_id, "reason": reason},
    )
    return primary


def resolve_reconciliation(db: Session, principal, case: m.IdentityReconciliation, decision: str, note: str) -> None:
    if case.status != "OPEN":
        raise conflict("This case has already been resolved")
    if decision not in {"MERGE", "NOT_DUPLICATE"}:
        raise bad_request("decision must be MERGE or NOT_DUPLICATE")
    if decision == "MERGE":
        if not case.candidate_student_id:
            raise bad_request("No candidate record to merge")
        primary = db.get(m.Student, case.primary_student_id)
        dup = db.get(m.Student, case.candidate_student_id)
        merge_students(db, principal, primary, dup, note or "Duplicate confirmed during reconciliation")
    case.status = "RESOLVED"
    case.decision = decision
    case.decision_note = note
    case.decided_by_id = principal.id
    case.decided_at = datetime.now(UTC)
    audit.record(db, principal, "identity.reconciliation_resolved", "identity_reconciliation", case.id,
                 student_id=case.primary_student_id, details={"decision": decision})
