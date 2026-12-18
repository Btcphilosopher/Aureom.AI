"""Attendance recording (class-limited for teachers), statistics, and academic records."""
from datetime import date, timedelta

from sqlalchemy import select

from app import models as m
from app.services import attendance as att


def _school_day(ref, school="NGP"):
    d = date.today()
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def test_teacher_records_own_class_register(client, as_user, ref, db):
    oak = ref.cls("NGP", "Y3", "Oak")
    h = as_user("teacher_ngp")
    day = _school_day(ref)
    reg = client.get(f"/api/attendance/classes/{oak.id}/register", headers=h,
                     params={"on": str(day), "session": "AM"}).json()
    assert reg["rows"]
    marks = [{"enrolment_id": r["enrolment_id"], "code": "/"} for r in reg["rows"]]
    marks[0] = {"enrolment_id": reg["rows"][0]["enrolment_id"], "code": "L", "minutes_late": 7}
    r = client.post(f"/api/attendance/classes/{oak.id}/register", headers=h,
                    json={"date": str(day), "session": "AM", "marks": marks})
    assert r.status_code == 200, r.text
    rec = db.scalar(select(m.AttendanceRecord).where(
        m.AttendanceRecord.enrolment_id == marks[0]["enrolment_id"], m.AttendanceRecord.date == day,
        m.AttendanceRecord.session == "AM"))
    assert rec.code.code == "L" and rec.minutes_late == 7


def test_teacher_cannot_record_another_class(client, as_user, ref):
    ash = ref.cls("NGP", "Y4", "Ash")
    h = as_user("teacher_ngp")
    day = _school_day(ref)
    rows = client.get(f"/api/attendance/classes/{ash.id}/register", headers=h,
                      params={"on": str(day), "session": "PM"}).json().get("rows", [])
    mem = ref.pupils_in(ash)[0]
    r = client.post(f"/api/attendance/classes/{ash.id}/register", headers=h, json={
        "date": str(day), "session": "PM", "marks": [{"enrolment_id": str(mem.enrolment_id), "code": "/"}]})
    assert r.status_code == 403
    assert isinstance(rows, list)


def test_future_dates_and_unknown_codes_rejected(client, as_user, ref):
    oak = ref.cls("NGP", "Y3", "Oak")
    mem = ref.pupils_in(oak)[0]
    h = as_user("reg_ngp")
    r = client.post(f"/api/attendance/classes/{oak.id}/register", headers=h, json={
        "date": str(date.today() + timedelta(days=3)), "session": "AM",
        "marks": [{"enrolment_id": str(mem.enrolment_id), "code": "/"}]})
    assert r.status_code == 400
    r = client.post(f"/api/attendance/classes/{oak.id}/register", headers=h, json={
        "date": str(_school_day(ref)), "session": "AM", "marks": [{"enrolment_id": str(mem.enrolment_id), "code": "ZZ"}]})
    assert r.status_code == 400


def test_amendment_is_audited(client, as_user, ref, db):
    oak = ref.cls("NGP", "Y3", "Oak")
    mem = ref.pupils_in(oak)[0]
    h = as_user("reg_ngp")
    day = _school_day(ref)
    for code in ["/", "I"]:
        r = client.post(f"/api/attendance/classes/{oak.id}/register", headers=h, json={
            "date": str(day), "session": "PM", "marks": [{"enrolment_id": str(mem.enrolment_id), "code": code}]})
        assert r.status_code == 200, r.text
    entry = db.scalar(select(m.AuditLog).where(m.AuditLog.action == "attendance.amend").order_by(m.AuditLog.id.desc()))
    assert entry and entry.details["from"] == "/" and entry.details["to"] == "I"


def test_percentage_calculation_excludes_not_required():
    class Row:
        possible, present, authorised, unauthorised, late = 10, 9, 1, 0, 0
        approved_educational = remote = early_departure = medical = 0

    s = att._to_summary(Row)
    assert s["attendance_pct"] == 90.0
    Row.possible, Row.present = 0, 0
    assert att._to_summary(Row)["attendance_pct"] is None


def test_attendance_statistics_and_patterns(client, as_user, ref):
    h = as_user("head_ngp")
    params = {"institution_id": str(ref.inst("NGP").id), "academic_year_id": str(ref.year("NGP").id)}
    ov = client.get("/api/attendance/overview", headers=h, params=params)
    assert ov.status_code == 200
    rep = client.get("/api/attendance/report", headers=h, params=params).json()
    assert rep
    pat = client.get("/api/attendance/patterns", headers=h, params=params)
    assert pat.status_code == 200


def test_academic_entry_report_publish_and_lock(client, as_user, ref, db):
    oak = ref.cls("NGP", "Y3", "Oak")
    st_id = ref.pupils_in(oak)[0].student_id
    h = as_user("teacher_ngp")
    r = client.post(f"/api/students/{st_id}/assessments", headers=h, json={
        "institution_id": str(ref.inst("NGP").id), "subject_id": str(ref.subject("NGP", "MAT").id),
        "assessment_type": "FORMATIVE", "title": "Times tables check", "assessed_on": str(_school_day(ref)),
        "score": 18, "max_score": 20})
    assert r.status_code == 201, r.text
    r = client.post(f"/api/students/{st_id}/assessments", headers=h, json={
        "institution_id": str(ref.inst("NGP").id), "subject_id": str(ref.subject("NGP", "MAT").id),
        "assessment_type": "FORMATIVE", "title": "Bad score", "assessed_on": str(_school_day(ref)),
        "score": 25, "max_score": 20})
    assert r.status_code in (400, 409, 422)
    rep = client.post(f"/api/students/{st_id}/reports", headers=h, json={
        "institution_id": str(ref.inst("NGP").id), "academic_year_id": str(oak.academic_year_id), "report_type": "TERM", "title": "Autumn report",
        "class_teacher_comment": "Working hard."})
    assert rep.status_code == 201, rep.text
    rid = rep.json()["id"]
    assert client.post(f"/api/reports/{rid}/publish", headers=h).status_code == 403  # teachers draft, heads publish
    assert client.post(f"/api/reports/{rid}/publish", headers=as_user("head_ngp")).status_code == 200
    r = client.patch(f"/api/reports/{rid}", headers=as_user("head_ngp"), json={"title": "Changed"})
    assert r.status_code == 409
    pdf = client.get(f"/api/students/{st_id}/transcript.pdf", headers=as_user("head_ngp"))
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"


def test_exam_system_integration_is_idempotent(client, as_user, ref, db):
    pupil = db.get(m.Student, ref.pupils_in(ref.cls("PCA", "Y11", "11N"))[0].student_id)
    payload = {"results": [{
        "child_id": pupil.child_id.lower().replace("-", " "), "institution_code": "PCA", "qualification": "Extended Project",
        "series": "Summer test", "subject_title": "EPQ", "grade": "A", "external_reference": "PCLX-TEST-1",
        "awarded_on": str(date.today() - timedelta(days=1))}, {
        "child_id": "PCL-99999999", "institution_code": "PCA", "qualification": "GCSE", "series": "x",
        "subject_title": "x", "grade": "1", "external_reference": "PCLX-TEST-2"}]}
    h = as_user("admin")
    r = client.post("/api/integrations/pcl-exam-system/results", headers=h, json=payload).json()["results"]
    assert [x["status"] for x in r] == ["STORED", "UNMATCHED"]
    payload["results"][0]["grade"] = "A*"
    client.post("/api/integrations/pcl-exam-system/results", headers=h, json=payload)
    rows = db.scalars(select(m.ExaminationResult).where(m.ExaminationResult.external_reference == "PCLX-TEST-1")).all()
    assert len(rows) == 1 and rows[0].grade == "A*" and rows[0].source == "PCL_EXAM_SYSTEM"
    # A teacher-level account at another school cannot push results here.
    r = client.post("/api/integrations/pcl-exam-system/results", headers=as_user("teacher_ngp"), json=payload).json()
    assert r["results"][0]["status"] == "FORBIDDEN"
