"""Academic years, class allocation, reassignment and end-of-year progression (history preserved)."""
from datetime import date, timedelta

from sqlalchemy import func, select

from app import models as m


def _next_year(client, h, ref, school="NGP"):
    cur = ref.year(school)
    y = cur.start_date.year + 1
    r = client.post("/api/academic-years", headers=h, json={
        "institution_id": str(ref.inst(school).id), "label": f"{y}/{(y + 1) % 100:02d}",
        "start_date": str(date(y, 9, 1)), "end_date": str(date(y + 1, 7, 31)), "copy_classes_from": str(cur.id)})
    assert r.status_code == 201, r.text
    return r.json()["id"]


def test_overlapping_academic_year_rejected(client, as_user, ref):
    cur = ref.year("NGP")
    r = client.post("/api/academic-years", headers=as_user("head_ngp"), json={
        "institution_id": str(ref.inst("NGP").id), "label": "2099/00",
        "start_date": str(cur.start_date + timedelta(days=30)), "end_date": str(cur.end_date + timedelta(days=30))})
    assert r.status_code == 409


def test_progression_promotes_and_preserves_history(client, as_user, ref, db):
    h = as_user("head_ngp")
    new_year_id = _next_year(client, h, ref)
    cur = ref.year("NGP")
    r = client.post("/api/progression-runs", headers=h, json={"from_academic_year_id": str(cur.id),
                                                               "to_academic_year_id": new_year_id})
    assert r.status_code == 201, r.text
    run_id = r.json()["id"]
    overview = client.get(f"/api/progression-runs/{run_id}", headers=h).json()
    leavers = [d for d in overview["decisions"] if d["from_year_group"] == "Year 6"]
    assert leavers and all(d["outcome"] == "LEAVE" for d in leavers)
    repeat = next(d for d in overview["decisions"] if d["from_year_group"] == "Year 2")
    r = client.patch(f"/api/progression-decisions/{repeat['decision_id']}", headers=h,
                     json={"outcome": "REPEAT", "note": "Agreed with family"})
    assert r.status_code == 200, r.text
    # Applying needs approval first.
    assert client.post(f"/api/progression-runs/{run_id}/apply", headers=h, json={}).status_code == 409
    assert client.post(f"/api/progression-runs/{run_id}/approve", headers=h).status_code == 200
    r = client.post(f"/api/progression-runs/{run_id}/apply", headers=h, json={"make_target_current": True})
    assert r.status_code == 200, r.text
    # Old placements are ended, not overwritten; new placements exist in the new year.
    st = repeat["student_id"]
    rows = db.scalars(select(m.ClassMembership).where(m.ClassMembership.student_id == st).order_by(
        m.ClassMembership.start_date)).all()
    assert rows[-2].status == "ENDED" and rows[-2].academic_year_id == cur.id
    assert rows[-1].status == "ACTIVE" and str(rows[-1].academic_year_id) == new_year_id
    assert rows[-1].year_group_id == rows[-2].year_group_id  # repeated the year
    db.refresh(cur)
    assert cur.status == "CLOSED"
    left = db.get(m.Student, leavers[0]["student_id"])
    assert left.status == "ALUMNI"
    assert db.scalar(select(func.count()).select_from(m.AlumniRecord).where(m.AlumniRecord.student_id == left.id))


def test_class_reassignment_keeps_previous_placement(client, as_user, ref, db):
    oak, ash = ref.cls("NGP", "Y3", "Oak"), ref.cls("NGP", "Y3", "Ash")
    mem = ref.pupils_in(oak)[0]
    eff = max(date.today(), mem.start_date + timedelta(days=1))
    r = client.post(f"/api/students/{mem.student_id}/placement", headers=as_user("reg_ngp"), json={
        "year_group_id": str(ref.yg("NGP", "Y3").id), "class_id": str(ash.id), "effective_date": str(eff),
        "reason": "Friendship groups"})
    assert r.status_code == 200, r.text
    db.refresh(mem)
    assert mem.status == "ENDED" and mem.end_date == eff - timedelta(days=1)
    assert db.scalar(select(m.ClassMembership).where(m.ClassMembership.enrolment_id == mem.enrolment_id,
                                                     m.ClassMembership.status == "ACTIVE")).class_id == ash.id


def test_class_capacity_enforced(client, as_user, ref, db):
    ash = ref.cls("NGP", "Y3", "Ash")
    r = client.patch(f"/api/classes/{ash.id}", headers=as_user("head_ngp"), json={"capacity": 1})
    assert r.status_code in (200, 409)
    ash.capacity = len(ref.pupils_in(ash))
    db.flush()
    mem = ref.pupils_in(ref.cls("NGP", "Y3", "Oak"))[0]
    r = client.post(f"/api/students/{mem.student_id}/placement", headers=as_user("reg_ngp"), json={
        "year_group_id": str(ref.yg("NGP", "Y3").id), "class_id": str(ash.id),
        "effective_date": str(max(date.today(), mem.start_date + timedelta(days=1))), "reason": "test"})
    assert r.status_code == 409 and "capacity" in r.text


def test_one_active_main_enrolment_enforced_by_database(db, ref):
    import pytest
    from sqlalchemy.exc import IntegrityError

    amara = ref.amara()
    with pytest.raises(IntegrityError):
        with db.begin_nested():
            db.add(m.Enrolment(student_id=amara.id, institution_id=ref.inst("NGP").id, admission_number="NGP-X1",
                               start_date=date.today(), status="ACTIVE", enrolment_type="MAIN"))
            db.flush()
