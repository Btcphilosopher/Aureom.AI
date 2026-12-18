"""Duplicate prevention, identity reconciliation and merging."""
from datetime import date

from sqlalchemy import select

from app import models as m
from app.services import identity, students


def _registration(ref, first, surname, dob, **extra):
    return {"institution_id": str(ref.inst("NGP").id), "academic_year_id": str(ref.year("NGP").id),
            "year_group_id": str(ref.yg("NGP", "Y3").id), "start_date": str(ref.year("NGP").start_date),
            "legal_first_name": first, "legal_surname": surname, "date_of_birth": str(dob), **extra}


def test_matching_scores_rank_true_duplicates_high():
    same, _ = identity.score_pair("Eleanor", "Hawthorne", date(2016, 5, 2), "ZZ1 1AA",
                                  "Eleanor", None, "Hawthorne", date(2016, 5, 2), "ZZ1 1AA")
    swapped, _ = identity.score_pair("Eleanor", "Hawthorne", date(2016, 2, 5), None,
                                     "Eleanor", None, "Hawthorne", date(2016, 5, 2), None)
    different, _ = identity.score_pair("Oscar", "Novak", date(2016, 5, 2), None,
                                       "Eleanor", None, "Hawthorne", date(2016, 5, 2), None)
    assert same >= 0.95 and swapped >= identity.CANDIDATE_THRESHOLD and different < identity.CANDIDATE_THRESHOLD


def test_direct_registration_blocks_second_child_id(client, as_user, ref, db):
    amara = ref.amara()
    before = db.scalar(select(m.Student.id).where(m.Student.legal_surname == "Lindqvist").limit(5))
    r = client.post("/api/students", headers=as_user("admin"),
                    json=_registration(ref, "Amara", "Lindqvist", amara.date_of_birth))
    assert r.status_code == 409
    assert any(c["child_id"] == amara.child_id for c in r.json()["detail"]["candidates"])
    # Overriding requires an explicit reason, and is audited.
    r = client.post("/api/students", headers=as_user("admin"),
                    json=_registration(ref, "Amara", "Lindqvist", amara.date_of_birth, confirm_no_duplicate=True))
    assert r.status_code == 400
    assert before is not None


def test_direct_registration_of_new_child(client, as_user, ref):
    r = client.post("/api/students", headers=as_user("reg_ngp"),
                    json=_registration(ref, "Quentin", "Brightwater", date(ref.year("NGP").start_date.year - 8, 2, 1)))
    assert r.status_code == 201, r.text
    assert r.json()["child_id"].startswith("PCL-")


def test_merge_retires_duplicate_id_and_lookup_redirects(db, client, as_user, ref, principal):
    p = principal()
    amara = ref.amara()
    dup = students.create_student(db, p, ref.inst("PCA"), {
        "legal_first_name": "Amara", "legal_surname": "Lindqvist", "date_of_birth": amara.date_of_birth})
    db.flush()
    r = client.post("/api/identity/merge", headers=as_user("admin"), json={
        "primary_student_id": str(amara.id), "duplicate_student_id": str(dup.id),
        "reason": "Duplicate registration created in error"})
    assert r.status_code == 200, r.text
    db.refresh(dup)
    assert dup.status == "MERGED" and dup.merged_into_id == amara.id
    legacy = db.scalar(select(m.StudentIdentifier).where(m.StudentIdentifier.value == dup.child_id))
    assert legacy.identifier_type == "LEGACY" and legacy.student_id == amara.id
    r = client.get(f"/api/students/lookup/{dup.child_id}", headers=as_user("admin"))
    assert r.json()["student_id"] == str(amara.id) and r.json()["redirected_from"] == dup.child_id
    # The retired ID can never be issued again: it still occupies students.child_id.
    assert db.scalar(select(m.Student).where(m.Student.child_id == dup.child_id)) is not None


def test_merge_refused_when_both_records_are_actively_enrolled(db, principal, ref):
    import pytest
    from fastapi import HTTPException

    a, b = ref.pupils_in(ref.cls("NGP", "Y3", "Oak"))[:2]
    with pytest.raises(HTTPException) as e:
        identity.merge_students(db, principal(), db.get(m.Student, a.student_id), db.get(m.Student, b.student_id), "x" * 6)
    assert e.value.status_code == 409


def test_reconciliation_queue_and_decision(db, client, as_user):
    cases = client.get("/api/identity/reconciliations", headers=as_user("admin")).json()
    items = cases if isinstance(cases, list) else cases.get("items", [])
    open_case = next(c for c in items if c["status"] == "OPEN")
    r = client.post(f"/api/identity/reconciliations/{open_case['id']}/decide", headers=as_user("admin"),
                    json={"decision": "NOT_DUPLICATE", "note": "Different children (checked with school)"})
    assert r.status_code == 200, r.text
    case = db.get(m.IdentityReconciliation, open_case["id"])
    assert case.status == "RESOLVED" and case.decision == "NOT_DUPLICATE"


def test_registrar_cannot_merge(client, as_user, ref):
    r = client.post("/api/identity/merge", headers=as_user("reg_ngp"), json={
        "primary_student_id": str(ref.amara().id), "duplicate_student_id": str(ref.theo().id), "reason": "testing"})
    assert r.status_code == 403
