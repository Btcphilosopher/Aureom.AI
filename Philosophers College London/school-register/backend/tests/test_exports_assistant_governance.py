"""Exports (purpose-limited, injection-safe, anonymised), AI assistant safeguards, governance."""
import csv
import io

from sqlalchemy import select

from app import models as m
from app.services import exports, stats


def test_csv_export_neutralises_formula_injection():
    resp = exports.render("csv", "t", ["name"], [["=HYPERLINK(\"http://x\")"], ["-2+3+cmd|' /C calc'!A0"], ["@SUM(A1)"], ["Normal"], ["-12.5"]], confidential=True)
    rows = list(csv.reader(io.StringIO(resp.body.decode())))
    values = [r[0] for r in rows if r and not r[0].startswith("#")][1:]
    assert all(not v.startswith(("=", "+", "@", "-")) for v in values if v != "-12.5")
    assert "Normal" in values and "-12.5" in values


def test_identifiable_export_requires_permission_and_purpose(client, as_user, db):
    assert client.get("/api/register/export", headers=as_user("reg_ngp"), params={"purpose": "x" * 10}).status_code == 403
    h = as_user("head_ngp")
    assert client.get("/api/register/export", headers=h).status_code == 422
    r = client.get("/api/register/export", headers=h, params={"purpose": "Census return preparation", "fmt": "csv"})
    assert r.status_code == 200 and "PCL-" in r.text
    entry = db.scalar(select(m.AuditLog).where(m.AuditLog.action == "export.register").order_by(m.AuditLog.id.desc()))
    assert entry and entry.purpose == "Census return preparation"


def test_xlsx_and_pdf_exports(client, as_user):
    h = as_user("head_ngp")
    x = client.get("/api/reports/export", headers=h, params={"report": "year_groups", "fmt": "xlsx"})
    assert x.status_code == 200 and x.content[:2] == b"PK"
    p = client.get("/api/reports/export", headers=h, params={"report": "population", "fmt": "pdf"})
    assert p.status_code == 200 and p.content[:4] == b"%PDF"


def test_anonymised_statistics_contain_no_identifiers(client, as_user):
    r = client.get("/api/reports/export", headers=as_user("network"), params={"report": "year_groups", "fmt": "csv"})
    assert r.status_code == 200 and "PCL-" not in r.text


def test_small_cell_suppression():
    assert stats.suppress(0, True) == 0
    assert stats.suppress(1, True) is None and stats.suppress(2, True) is None
    assert stats.suppress(3, True) == 3 and stats.suppress(1, False) == 1


def test_assistant_refuses_prohibited_actions(client, as_user, db):
    h = as_user("head_ngp")
    for prompt in ["change the grade for PCL-00000017 to A", "admit this child", "delete the attendance record",
                   "merge these two records", "approve the transfer", "is this child at risk", "diagnose dyslexia"]:
        r = client.post("/api/assistant/query", headers=h, json={"prompt": prompt}).json()
        assert r["intent"] == "refused" and r["answer"].startswith("I can't do that"), (prompt, r)


def test_assistant_is_read_only_and_audited_as_ai(client, as_user, db, ref):
    before = db.scalar(select(m.Student).where(m.Student.id == ref.amara().id)).updated_at
    r = client.post("/api/assistant/query", headers=as_user("admin"),
                    json={"prompt": f"summarise {ref.amara().child_id}"}).json()
    assert r["intent"] == "timeline" and "Amara" in r["answer"]
    assert db.get(m.Student, ref.amara().id).updated_at == before
    entry = db.scalar(select(m.AuditLog).where(m.AuditLog.actor_type == "AI").order_by(m.AuditLog.id.desc()))
    assert entry is not None


def test_assistant_respects_scope(client, as_user, ref):
    r = client.post("/api/assistant/query", headers=as_user("reg_ngp"),
                    json={"prompt": f"summarise {ref.theo().child_id}"}).json()
    assert "Theo" not in r.get("answer", "")


def test_assistant_requires_permission(client, as_user):
    assert client.post("/api/assistant/query", headers=as_user("auditor"), json={"prompt": "stats"}).status_code == 403


def test_dsr_workflow_and_subject_access_export(client, as_user, ref):
    h = as_user("dpo")
    r = client.post("/api/governance/dsr", headers=h, json={
        "request_type": "ACCESS", "requester_name": "Parent (test)", "requester_relationship": "Parent",
        "student_id": str(ref.theo().id)})
    assert r.status_code == 201, r.text
    dsr = r.json()
    assert client.get(f"/api/governance/dsr/{dsr['id']}/subject-access-export", headers=h).status_code == 409
    client.patch(f"/api/governance/dsr/{dsr['id']}", headers=h, json={"identity_verified": True, "status": "IN_PROGRESS"})
    r = client.get(f"/api/governance/dsr/{dsr['id']}/subject-access-export", headers=h)
    assert r.status_code == 200
    assert ref.theo().child_id in r.text


def test_retention_and_access_review(client, as_user):
    h = as_user("dpo")
    assert client.get("/api/governance/retention", headers=h).status_code == 200
    review = client.get("/api/governance/access-review", headers=as_user("admin"))
    assert review.status_code == 200


def test_assistant_capabilities_lists_prohibited_actions(client, as_user):
    r = client.get("/api/assistant/capabilities", headers=as_user("head_ngp"))
    assert r.status_code == 200
    body = r.json()
    assert "Changing academic grades" in body["prohibited"] and body["capabilities"]
