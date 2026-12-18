"""Permanent Child ID engine: format, uniqueness, concurrency, immutability and lookup."""
import threading

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from app import models as m
from app.services import child_id as cid
from app.services import students


def test_format_matches_configured_scheme(db):
    scheme = cid.default_scheme(db)
    assert cid.format_child_id(scheme, 1) == "PCL-00000001"
    luhn = m.IdScheme(name="t", prefix="LUH", digits=6, separator="-", check_digit=True)
    formatted = cid.format_child_id(luhn, 42)
    assert formatted.startswith("LUH-000042") and len(formatted) == len("LUH-000042") + 1
    assert cid.luhn_valid(formatted.split("-")[1])


def test_normalise_accepts_common_variants():
    for raw in ["PCL-00000017", "pcl 00000017", "PCL00000017", " pcl-00000017 "]:
        assert cid.normalise_child_id(raw) == "PCL-00000017"
    assert cid.normalise_child_id("Amelia") is None


def test_sequential_allocation_is_unique_and_not_name_derived(db, principal, ref):
    p = principal()
    inst = ref.inst("NGP")
    data = {"legal_first_name": "Sam", "legal_surname": "Identical", "date_of_birth": ref.amara().date_of_birth}
    a = students.create_student(db, p, inst, dict(data))
    b = students.create_student(db, p, inst, dict(data))
    assert a.child_id != b.child_id
    assert "SAM" not in a.child_id.upper() and str(data["date_of_birth"].year) not in a.child_id
    ids = db.scalars(select(m.Student.child_id)).all()
    assert len(ids) == len(set(ids))


def test_random_allocation_scheme_is_unique(db):
    scheme = m.IdScheme(name="Random test", prefix="RND", digits=6, separator="-", allocation="RANDOM")
    db.add(scheme)
    db.flush()
    issued = {cid.allocate_child_id(db, scheme.id)[0] for _ in range(200)}
    assert len(issued) == 200
    assert all(i.startswith("RND-") for i in issued)


def test_concurrent_allocation_never_duplicates(engine):
    """Several connections allocating at once (row lock on the scheme) must never issue the same ID."""
    with Session(engine) as s:
        scheme = s.scalar(select(m.IdScheme).where(m.IdScheme.prefix == "CCY"))
        if scheme is None:
            scheme = m.IdScheme(name="Concurrency test", prefix="CCY", digits=8, separator="-")
            s.add(scheme)
            s.commit()
        scheme_id = scheme.id
    results: list[str] = []
    lock = threading.Lock()

    def worker():
        for _ in range(15):
            with Session(engine) as s:
                value, _ = cid.allocate_child_id(s, scheme_id)
                s.commit()
            with lock:
                results.append(value)

    threads = [threading.Thread(target=worker) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(results) == 90 and len(set(results)) == 90


def test_child_id_is_immutable_at_database_level(db, ref):
    amara = ref.amara()
    with pytest.raises(DBAPIError, match="permanent"):
        with db.begin_nested():
            db.execute(text("UPDATE students SET child_id = 'PCL-99999999' WHERE id = :i"), {"i": amara.id})


def test_issued_child_id_identifier_cannot_be_deleted(db, ref):
    amara = ref.amara()
    with pytest.raises(DBAPIError, match="cannot be removed"):
        with db.begin_nested():
            db.execute(text("DELETE FROM student_identifiers WHERE student_id = :i AND identifier_type = 'CHILD_ID'"),
                       {"i": amara.id})


def test_student_rows_cannot_be_deleted(db, ref):
    with pytest.raises(DBAPIError, match="cannot be deleted"):
        with db.begin_nested():
            db.execute(text("DELETE FROM students WHERE id = :i"), {"i": ref.amara().id})


def test_identity_update_never_changes_child_id_and_keeps_history(client, as_user, ref):
    amara = ref.amara()
    before = amara.child_id
    r = client.patch(f"/api/students/{amara.id}/identity", headers=as_user("admin"), json={
        "changes": {"preferred_name": "Mara", "child_id": "PCL-00000001"}, "reason": "Family request recorded"})
    assert r.status_code in (400, 422)  # child_id is not an editable field
    r = client.patch(f"/api/students/{amara.id}/identity", headers=as_user("admin"), json={
        "changes": {"preferred_name": "Mara"}, "reason": "Family request recorded"})
    assert r.status_code == 200, r.text
    hist = client.get(f"/api/students/{amara.id}/identity-history", headers=as_user("admin")).json()
    rows = hist["history"]
    assert any(h["field"] == "preferred_name" and h["new_value"] == "Mara" for h in rows)
    assert ref.student(before).id == amara.id


def test_lookup_search_and_qr(client, as_user, ref):
    amara = ref.amara()
    h = as_user("admin")
    r = client.get(f"/api/students/lookup/{amara.child_id.lower().replace('-', ' ')}", headers=h)
    assert r.status_code == 200 and r.json()["student_id"] == str(amara.id)
    r = client.get("/api/students/search", headers=h, params={"q": amara.child_id})
    body = r.json()
    items = body if isinstance(body, list) else body.get("items", body.get("results", []))
    assert any(i["child_id"] == amara.child_id for i in items)
    r = client.get(f"/api/students/{amara.id}/qr.svg", headers=h)
    assert r.status_code == 200 and "<svg" in r.text
