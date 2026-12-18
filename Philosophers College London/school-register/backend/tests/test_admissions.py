"""Admissions workflow: validation, duplicate review, approval, waiting list and bulk import."""
import io
from datetime import date

from sqlalchemy import func, select

from app import models as m


def _application(ref, school="NGP", yg="R", **kw):
    year = ref.year(school)
    start = year.start_date.year
    dob = {"R": date(start - 5, 3, 1), "Y3": date(start - 8, 3, 1), "Y7": date(start - 12, 3, 1)}[yg]
    body = {"institution_id": str(ref.inst(school).id), "academic_year_id": str(year.id),
            "proposed_year_group_id": str(ref.yg(school, yg).id),
            "proposed_admission_date": str(max(date.today(), year.start_date)),
            "legal_first_name": "Juniper", "legal_surname": "Ravenscroft", "date_of_birth": str(dob),
            "guardians": [{"first_name": "Lee", "surname": "Ravenscroft", "phone_primary": "07700 900123",
                           "relationship_type": "Parent", "is_emergency_contact": True,
                           "has_parental_responsibility": True}]}
    body.update(kw)
    return body


def test_full_admission_issues_one_child_id(client, as_user, ref, db):
    reg, head = as_user("reg_ngp"), as_user("head_ngp")
    r = client.post("/api/admissions", headers=reg, json=_application(ref))
    assert r.status_code == 201, r.text
    aid = r.json()["id"]
    r = client.post(f"/api/admissions/{aid}/submit", headers=reg)
    assert r.json()["status"] == "VALIDATED", r.json()
    # Registrars prepare; approval (which issues the Child ID) needs admissions.approve.
    assert client.post(f"/api/admissions/{aid}/approve", headers=reg).status_code == 403
    r = client.post(f"/api/admissions/{aid}/approve", headers=head)
    assert r.status_code == 200, r.text
    adm = db.get(m.Admission, aid)
    st = db.get(m.Student, adm.student_id)
    assert st.child_id.startswith("PCL-") and adm.status == "APPROVED"
    assert db.scalar(select(func.count()).select_from(m.Enrolment).where(m.Enrolment.student_id == st.id)) == 1
    assert db.scalar(select(func.count()).select_from(m.StudentGuardianRelationship).where(
        m.StudentGuardianRelationship.student_id == st.id)) == 1


def test_validation_errors_block_approval(client, as_user, ref):
    reg = as_user("reg_ngp")
    aid = client.post("/api/admissions", headers=reg, json=_application(ref, guardians=[])).json()["id"]
    r = client.post(f"/api/admissions/{aid}/submit", headers=reg).json()
    assert r["status"] == "SUBMITTED" and any("guardian" in e.lower() for e in r["validation_errors"])
    assert client.post(f"/api/admissions/{aid}/approve", headers=as_user("head_ngp")).status_code == 409


def test_duplicate_review_links_existing_identity(client, as_user, ref, db):
    """An application for a child already known to the network never creates a second Child ID."""
    amara = ref.amara()
    reg = as_user("reg_pca")
    aid = client.post("/api/admissions", headers=reg, json=_application(
        ref, school="PCA", yg="Y7", legal_first_name="Amara", legal_surname="Lindqvist",
        date_of_birth=str(amara.date_of_birth))).json()["id"]
    r = client.post(f"/api/admissions/{aid}/submit", headers=reg).json()
    assert r["status"] == "DUPLICATE_REVIEW"
    assert any(c["child_id"] == amara.child_id for c in r["duplicate_candidates"])
    assert client.post(f"/api/admissions/{aid}/approve", headers=as_user("head_pca")).status_code == 409
    r = client.post(f"/api/admissions/{aid}/resolve-duplicate", headers=as_user("head_pca"), json={
        "decision": "LINK_EXISTING", "student_id": str(amara.id), "note": "Confirmed same child with parent"})
    assert r.status_code == 200
    count_before = db.scalar(select(func.count()).select_from(m.Student))
    # Amara is actively enrolled at the Academy, so approval must refuse a second concurrent main enrolment.
    r = client.post(f"/api/admissions/{aid}/approve", headers=as_user("head_pca"))
    assert r.status_code == 409
    assert db.scalar(select(func.count()).select_from(m.Student)) == count_before


def test_waiting_list_positions(client, as_user, ref):
    reg = as_user("reg_ngp")
    ids = []
    for name in ["Olwen", "Peregrine"]:
        aid = client.post("/api/admissions", headers=reg, json=_application(ref, legal_first_name=name)).json()["id"]
        client.post(f"/api/admissions/{aid}/submit", headers=reg)
        r = client.post(f"/api/admissions/{aid}/decision", headers=reg, json={"status": "WAITING_LIST",
                                                                              "reason": "Reception full"})
        assert r.status_code == 200, r.text
        ids.append(r.json()["waiting_list_position"])
    assert ids[1] == ids[0] + 1


def test_bulk_import_csv_flags_problems_and_duplicates(client, as_user, ref, db):
    reg = as_user("reg_ngp")
    tpl = client.get("/api/admissions/import-template.csv", headers=reg)
    assert tpl.status_code == 200
    header = tpl.text.splitlines()[0]
    cols = header.split(",")
    known = __import__("app.models", fromlist=["Student"]).Student
    existing = db.get(known, ref.pupils_in(ref.cls("NGP", "R", "Oak"))[0].student_id)
    start = ref.year("NGP").start_date.year

    def row(**v):
        return ",".join(str(v.get(c, "")) for c in cols)

    yg = "R"
    lines = [header,
             row(legal_first_name="Ione", legal_surname="Castellano", date_of_birth=date(start - 5, 1, 9), year_group=yg,
                 year_group_code=yg, guardian_first_name="Kit", guardian_surname="Castellano",
                 guardian_phone="07700 900555", guardian_relationship="Parent"),
             row(legal_first_name=existing.legal_first_name, legal_surname=existing.legal_surname,
                 date_of_birth=existing.date_of_birth, year_group=yg, year_group_code=yg, guardian_first_name="X",
                 guardian_surname=existing.legal_surname, guardian_phone="07700 900556", guardian_relationship="Parent"),
             row(legal_first_name="", legal_surname="Nameless", date_of_birth="not-a-date")]
    files = {"file": ("intake.csv", io.BytesIO("\n".join(lines).encode()), "text/csv")}
    r = client.post("/api/admissions/import", headers=reg, files=files,
                    data={"institution_id": str(ref.inst("NGP").id), "academic_year_id": str(ref.year("NGP").id)})
    assert r.status_code in (200, 201), r.text
    body = r.json()
    statuses = [x["status"] for x in body["results"]]
    assert body["rows"] == 3
    assert "VALIDATED" in statuses and "DUPLICATE_REVIEW" in statuses
    assert body["with_errors"] >= 1
