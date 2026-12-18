"""Authentication, MFA, RBAC, cross-school isolation, sensitive-record restrictions and audit integrity."""
import pyotp
import pytest
from conftest import EMAILS, PASSWORD, login
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError

from app import models as m
from app.services import audit


def test_login_wrong_password_and_lockout(client, db):
    email = EMAILS["reg_rsp"]
    for _ in range(5):
        r = client.post("/api/auth/login", json={"email": email, "password": "wrong-password-123"})
        assert r.status_code == 401
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code in (401, 423)
    user = db.scalar(select(m.User).where(m.User.email == email))
    assert user.locked_until is not None


def test_unknown_user_gets_same_error(client):
    r = client.post("/api/auth/login", json={"email": "nobody@pcl-demo.example", "password": "whatever-123456"})
    assert r.status_code == 401 and r.json()["detail"] == "Incorrect email or password"


def test_requests_without_token_rejected(client):
    assert client.get("/api/register").status_code == 401
    assert client.get("/api/register", headers={"Authorization": "Bearer not-a-token"}).status_code == 401


def test_logout_revokes_session(client):
    h = login(client, "reg_ngp")
    assert client.get("/api/auth/me", headers=h).status_code == 200
    assert client.post("/api/auth/logout", headers=h).status_code == 200
    assert client.get("/api/auth/me", headers=h).status_code == 401


def test_mfa_enrolment_and_challenge(client):
    h = login(client, "dpo")
    secret = client.post("/api/auth/mfa/setup", headers=h).json()["secret"]
    assert client.post("/api/auth/mfa/enable", headers=h, json={"code": "000000"}).status_code == 400
    assert client.post("/api/auth/mfa/enable", headers=h, json={"code": pyotp.TOTP(secret).now()}).status_code == 200
    r = client.post("/api/auth/login", json={"email": EMAILS["dpo"], "password": PASSWORD}).json()
    assert r["mfa_required"] and "access_token" not in r
    bad = client.post("/api/auth/mfa/verify", json={"challenge": r["mfa_challenge"], "code": "123456"})
    assert bad.status_code == 401
    ok = client.post("/api/auth/mfa/verify", json={"challenge": r["mfa_challenge"], "code": pyotp.TOTP(secret).now()})
    assert ok.status_code == 200 and ok.json()["access_token"]


@pytest.mark.parametrize("who,path,expected", [
    ("teacher_ngp", "/api/users", 403),
    ("teacher_ngp", "/api/audit", 403),
    ("reg_ngp", "/api/audit", 403),
    ("auditor", "/api/register", 403),
    ("auditor", "/api/audit", 200),
    ("dpo", "/api/governance/dsr", 200),
    ("reg_ngp", "/api/governance/dsr", 403),
    ("teacher_ngp", "/api/identity/reconciliations", 403),
])
def test_role_based_access(client, as_user, who, path, expected):
    assert client.get(path, headers=as_user(who)).status_code == expected


def test_cross_school_isolation(client, as_user, ref, db):
    ngp_pupil = ref.pupils_in(ref.cls("NGP", "Y2", "Oak"))[0].student_id
    st = db.get(m.Student, ngp_pupil)
    # Only pupils who have never attended Riverside are hidden from Riverside staff.
    attended_rsp = db.scalar(select(m.Enrolment.id).where(m.Enrolment.student_id == st.id,
                                                          m.Enrolment.institution_id == ref.inst("RSP").id))
    if attended_rsp is None:
        assert client.get(f"/api/students/{st.id}", headers=as_user("reg_rsp")).status_code == 404
    reg = client.get("/api/register", headers=as_user("reg_rsp"), params={"q": st.child_id}).json()
    assert all(row["child_id"] != st.child_id for row in reg["items"]) or attended_rsp
    # Register for a Riverside registrar contains only Riverside pupils.
    rows = client.get("/api/register", headers=as_user("reg_rsp"), params={"page_size": 200}).json()["items"]
    assert rows and {r["school"] for r in rows} == {"Riverside Primary School"}


def test_network_admin_sees_all_group_schools(client, as_user):
    rows = client.get("/api/register", headers=as_user("network"), params={"page_size": 500}).json()["items"]
    assert {"Northgate Primary School", "Riverside Primary School", "Philosopher's College Academy"} <= {r["school"] for r in rows}


def _support_student(db, ref, sensitivity):
    rec = db.scalar(select(m.EducationalSupportRecord).where(
        m.EducationalSupportRecord.institution_id == ref.inst("NGP").id,
        m.EducationalSupportRecord.sensitivity == sensitivity))
    return rec


def test_support_records_restricted(client, as_user, db, ref):
    rec = _support_student(db, ref, "SUPPORT")
    assert client.get(f"/api/students/{rec.student_id}/support", headers=as_user("reg_ngp")).status_code == 403
    assert client.get(f"/api/students/{rec.student_id}/support", headers=as_user("teacher_ngp")).status_code == 403
    r = client.get(f"/api/students/{rec.student_id}/support", headers=as_user("senco_ngp"))
    assert r.status_code == 200 and any(x["id"] == str(rec.id) for x in r.json()["records"])


def test_safeguarding_visible_only_to_dsl(client, as_user, db, ref):
    rec = _support_student(db, ref, "SAFEGUARDING")
    senco = client.get(f"/api/students/{rec.student_id}/support", headers=as_user("senco_ngp")).json()
    assert all(x["sensitivity"] != "SAFEGUARDING" for x in senco["records"])
    dsl = client.get(f"/api/students/{rec.student_id}/support", headers=as_user("dsl_ngp")).json()
    assert any(x["id"] == str(rec.id) for x in dsl["records"])


def test_sensitive_fields_encrypted_at_rest(db, ref):
    rec = _support_student(db, ref, "SAFEGUARDING")
    raw = db.execute(text("SELECT details FROM educational_support_records WHERE id = :i"), {"i": rec.id}).scalar()
    assert raw and "secure safeguarding system" not in raw
    assert "secure safeguarding system" in rec.details


def test_guardian_contact_restrictions_hidden_without_permission(client, as_user, db):
    rel = db.scalar(select(m.StudentGuardianRelationship).where(
        m.StudentGuardianRelationship.contact_restrictions.is_not(None)))
    teacher = client.get(f"/api/students/{rel.student_id}/guardians", headers=as_user("reg_ngp")).json()
    items = teacher["relationships"]
    row = next(g for g in items if g["id"] == str(rel.id))
    assert not row.get("contact_restrictions") and row["has_restrictions"] is True
    head = client.get(f"/api/students/{rel.student_id}/guardians", headers=as_user("head_ngp")).json()
    items = head["relationships"]
    row = next(g for g in items if g["id"] == str(rel.id))
    assert row["contact_restrictions"]


def test_viewing_a_record_is_audited(client, as_user, ref, db):
    amara = ref.amara()
    client.get(f"/api/students/{amara.id}", headers=as_user("reg_pca"))
    entry = db.scalar(select(m.AuditLog).where(m.AuditLog.action == "student.view",
                                               m.AuditLog.student_id == amara.id).order_by(m.AuditLog.id.desc()))
    assert entry is not None


def test_audit_chain_verifies_and_detects_tampering(db, client, as_user):
    r = client.get("/api/audit/verify", headers=as_user("auditor")).json()
    assert r["valid"] is True
    # Tampering requires bypassing the append-only trigger; verification must then fail.
    with pytest.raises(DBAPIError, match="append-only"):
        with db.begin_nested():
            db.execute(text("UPDATE audit_logs SET action = 'tampered' WHERE id = (SELECT min(id) FROM audit_logs)"))
    with db.begin_nested():
        db.execute(text("ALTER TABLE audit_logs DISABLE TRIGGER trg_audit_append_only"))
        db.execute(text("UPDATE audit_logs SET action = 'tampered' WHERE id = (SELECT min(id) FROM audit_logs)"))
        db.execute(text("ALTER TABLE audit_logs ENABLE TRIGGER trg_audit_append_only"))
    assert audit.verify_chain(db)["valid"] is False


def test_security_headers(client):
    r = client.get("/api/health")
    assert r.headers["X-Content-Type-Options"] == "nosniff"
    assert r.headers["X-Frame-Options"] == "DENY"
    assert "noindex" in r.headers["X-Robots-Tag"]
    assert "Disallow: /" in client.get("/robots.txt").text


def test_production_refuses_development_secrets():
    from app.core.config import Settings

    dev = Settings.model_fields
    unsafe = Settings(_env_file=None, environment="production", secret_key=dev["secret_key"].default,
                      data_encryption_key=dev["data_encryption_key"].default, demo_mode=True)
    problems = unsafe.production_problems()
    assert any("SECRET_KEY" in p for p in problems)
    assert any("DATA_ENCRYPTION_KEY" in p for p in problems)
    assert any("DEMO_MODE" in p for p in problems)
    safe = Settings(environment="production", secret_key="x" * 48, data_encryption_key="a2V5LWZvci10ZXN0cy1vbmx5LTAxMjM0NTY3ODlhYg==",
                    demo_mode=False, enforce_mfa=True)
    assert safe.production_problems() == []
    assert Settings(environment="development").production_problems() == []
