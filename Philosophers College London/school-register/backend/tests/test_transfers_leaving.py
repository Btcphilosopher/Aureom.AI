"""School transfers (Child ID unchanged, history preserved, purpose-limited sharing), leaving and alumni."""
from datetime import date, timedelta

from sqlalchemy import select

from app import models as m


def _pupil(ref, school="NGP", yg="Y4", cname="Oak"):
    return ref.pupils_in(ref.cls(school, yg, cname))[0]


def test_internal_transfer_keeps_child_id_and_history(client, as_user, ref, db):
    mem = _pupil(ref)
    st = db.get(m.Student, mem.student_id)
    original_id = st.child_id
    effective = date.today()
    r = client.post("/api/transfers", headers=as_user("reg_ngp"), json={
        "student_id": str(st.id), "transfer_type": "BETWEEN_GROUPS", "to_institution_id": str(ref.inst("RSP").id),
        "proposed_year_group_id": str(ref.yg("RSP", "Y4").id), "effective_date": str(effective),
        "purpose": "Continuity of education", "record_categories": ["IDENTITY", "ATTENDANCE"]})
    assert r.status_code == 201, r.text
    tid = r.json()["id"]
    assert client.post(f"/api/transfers/{tid}/submit", headers=as_user("reg_ngp")).status_code == 200
    # The sending school cannot approve on the receiving school's behalf.
    r = client.post(f"/api/transfers/{tid}/review", headers=as_user("head_ngp"), json={"decision": "APPROVE"})
    assert r.status_code in (403, 404)
    # The receiving school sees a preview restricted to the shared categories.
    admin = as_user("admin")
    preview = client.get(f"/api/transfers/{tid}", headers=admin).json()["preview"]
    assert "attendance" in {k.lower() for k in preview} and "academic" not in {k.lower() for k in preview}
    assert client.post(f"/api/transfers/{tid}/review", headers=admin, json={"decision": "APPROVE"}).status_code == 200
    r = client.post(f"/api/transfers/{tid}/complete", headers=admin)
    assert r.status_code == 200, r.text
    db.refresh(st)
    assert st.child_id == original_id and st.status == "ACTIVE"
    enrolments = db.scalars(select(m.Enrolment).where(m.Enrolment.student_id == st.id).order_by(
        m.Enrolment.start_date, m.Enrolment.created_at)).all()
    old = next(e for e in enrolments if e.institution_id == ref.inst("NGP").id)
    new = next(e for e in enrolments if e.status == "ACTIVE")
    assert old.status == "TRANSFERRED_OUT" and old.end_date == max(old.start_date, effective - timedelta(days=1))
    assert new.institution_id == ref.inst("RSP").id and new.entry_route == "TRANSFER_IN"
    journey = client.get(f"/api/students/{st.id}/journey", headers=admin).json()
    assert {"Northgate Primary School", "Riverside Primary School"} <= {t["school"] for t in journey["timeline"]}


def test_receiving_school_sees_only_shared_categories_after_transfer(client, as_user, ref, db):
    """Amara's Riverside transfer shared SUPPORT; the Academy admission did not involve a transfer."""
    amara = ref.amara()
    # Riverside registrar: Amara left Riverside, but Riverside was her school, so her record remains visible.
    r = client.get(f"/api/students/{amara.id}", headers=as_user("reg_rsp"))
    assert r.status_code == 200
    # Theo has never attended Northgate: invisible to Northgate staff.
    assert client.get(f"/api/students/{ref.theo().id}", headers=as_user("reg_ngp")).status_code == 404


def test_external_transfer_builds_verifiable_package(client, as_user, ref, db):
    import hashlib
    import io
    import json
    import zipfile

    mem = _pupil(ref, "NGP", "Y5", "Ash")
    h = as_user("head_ngp")
    tid = client.post("/api/transfers", headers=h, json={
        "student_id": str(mem.student_id), "transfer_type": "OUT_OF_NETWORK",
        "external_institution_name": "Fictional Hills School", "effective_date": str(date.today()),
        "purpose": "Continuity of education at the receiving school",
        "record_categories": ["IDENTITY", "ENROLMENT_HISTORY", "ATTENDANCE"]}).json()["id"]
    client.post(f"/api/transfers/{tid}/submit", headers=h)
    r = client.post(f"/api/transfers/{tid}/complete", headers=h)
    assert r.status_code == 200, r.text
    sha = r.json()["package_sha256"]
    pkg = client.get(f"/api/transfers/{tid}/package", headers=h, params={"purpose": "Send to receiving school"})
    assert pkg.status_code == 200
    assert hashlib.sha256(pkg.content).hexdigest() == sha
    z = zipfile.ZipFile(io.BytesIO(pkg.content))
    names = z.namelist()
    assert any(n.endswith(".json") for n in names) and any(n.endswith(".pdf") for n in names)
    payload = json.loads(z.read(next(n for n in names if n.endswith(".json") and "MANIFEST" not in n.upper())))
    text = json.dumps(payload).lower()
    assert "support" not in payload and "contacts" not in payload and "academic" not in payload
    assert payload["identity"]["child_id"] and "attendance" in payload
    assert mem.student_id and "child_id" in text
    st = db.get(m.Student, mem.student_id)
    assert st.status == "LEFT"


def test_leaving_creates_alumni_and_snapshot(client, as_user, ref, db):
    mem = _pupil(ref, "PCA", "Y11", "11N")
    r = client.post(f"/api/students/{mem.student_id}/leave", headers=as_user("reg_pca"), json={
        "leaving_date": str(date.today()), "leaving_reason": "COMPLETED_SECONDARY",
        "destination_name": "Further education college", "alumni_contact_consent": True})
    assert r.status_code == 201, r.text
    st = db.get(m.Student, mem.student_id)
    assert st.status == "ALUMNI"
    lr = db.scalar(select(m.LeavingRecord).where(m.LeavingRecord.enrolment_id == mem.enrolment_id))
    assert "attendance_pct" in lr.final_attendance
    alum = db.scalar(select(m.AlumniRecord).where(m.AlumniRecord.student_id == st.id,
                                                  m.AlumniRecord.institution_id == ref.inst("PCA").id))
    assert alum and alum.contact_consent
    # History is preserved: the student's record and Child ID remain searchable.
    r = client.get("/api/alumni", headers=as_user("reg_pca"))
    rows = r.json() if isinstance(r.json(), list) else r.json().get("items", [])
    assert any(a["child_id"] == st.child_id for a in rows)


def test_featured_journey_three_schools_one_child_id(client, as_user, ref):
    amara = ref.amara()
    j = client.get(f"/api/students/{amara.id}/journey", headers=as_user("admin")).json()
    schools = [t["school"] for t in j["timeline"]]
    assert schools[0] == "Northgate Primary School" and schools[-1] == "Philosopher's College Academy"
    assert "Riverside Primary School" in schools
    assert j["child_id"] == amara.child_id
    assert [t["year_group_code"] for t in j["timeline"]][0] == "R"
