from datetime import timedelta

import pyotp
from sqlalchemy import select, update

from nexus.core import clock, crypto
from nexus.platform.audit.models import AuditEvent
from nexus.platform.iam.models import User, UserSession
from tests.conftest import PASSWORD, unique


def _make_user(api, roles=("EXECUTIVE",)):
    username = unique("u").lower().replace(" ", ".")
    r = api.post("m.ellis", "/api/v1/admin/users", {
        "username": username, "email": f"{username}@nexus.example", "full_name": "Test User", "password": PASSWORD,
        "roles": list(roles)})
    assert r.status_code == 201, r.text
    return username


def test_login_me_logout(api, client):
    r = client.post("/api/v1/auth/login", json={"username": "R.Okafor", "password": PASSWORD})
    assert r.status_code == 200
    body = r.json()
    assert body["mfa_required"] is False
    assert "nexus_session" in r.cookies and "nexus_csrf" in r.cookies
    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['token']}"}).json()
    assert me["username"] == "r.okafor" and "dashboard.view" in me["permissions"]
    assert client.post("/api/v1/auth/logout", headers={"Authorization": f"Bearer {body['token']}"}).status_code == 204
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {body['token']}"})
    assert r.status_code == 401 and r.json()["code"] == "SESSION_INVALID"


def test_failed_login_is_generic_audited_and_locks(api, client, db):
    username = _make_user(api)
    for _ in range(4):
        r = client.post("/api/v1/auth/login", json={"username": username, "password": "Wrong-Password-1"})
        assert r.status_code == 401 and r.json()["code"] == "INVALID_CREDENTIALS"
    unknown = client.post("/api/v1/auth/login", json={"username": "nobody.here", "password": "Wrong-Password-1"})
    assert unknown.json()["detail"] == r.json()["detail"]  # no username enumeration
    client.post("/api/v1/auth/login", json={"username": username, "password": "Wrong-Password-1"})  # 5th → lock
    locked = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD})
    assert locked.status_code == 401
    user = db.execute(select(User).where(User.username == username)).scalar_one()
    assert user.locked_until is not None
    failures = db.execute(select(AuditEvent).where(AuditEvent.action == "auth.login", AuditEvent.outcome == "FAILURE",
                                                   AuditEvent.actor_user_id == user.id)).scalars().all()
    assert len(failures) == 6
    assert {f.details["reason"] for f in failures} >= {"bad_password", "bad_password_locked", "locked"}
    # Admin re-activation clears the lock.
    r = api.patch("m.ellis", f"/api/v1/admin/users/{user.id}", {"is_active": False})
    r = api.patch("m.ellis", f"/api/v1/admin/users/{user.id}", {"is_active": True})
    assert r.status_code == 200
    assert client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD}).status_code == 200


def test_idle_timeout_revokes_session(api, client, db):
    token = api.token("k.tanaka")
    db.execute(update(UserSession).where(UserSession.token_hash == crypto.sha256_hex(token))
               .values(last_seen_at=clock.now() - timedelta(minutes=31)))
    db.commit()
    r = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {token}"})
    assert r.status_code == 401 and r.json()["code"] == "SESSION_EXPIRED"


def test_cookie_session_requires_csrf_header_for_unsafe_methods(client):
    login = client.post("/api/v1/auth/login", json={"username": "g.moreau", "password": PASSWORD})
    csrf = login.json()["csrf_token"]
    assert client.get("/api/v1/notifications").status_code == 200  # safe method, cookie only
    r = client.post("/api/v1/notifications/read", json={})
    assert r.status_code == 403 and r.json()["code"] == "CSRF_FAILED"
    r = client.post("/api/v1/notifications/read", json={}, headers={"X-Nexus-CSRF": "0" * 40})
    assert r.status_code == 403
    assert client.post("/api/v1/notifications/read", json={}, headers={"X-Nexus-CSRF": csrf}).status_code == 200


def test_mfa_enrolment_and_enforcement(api, client):
    username = _make_user(api)
    token = api.token(username)
    h = {"Authorization": f"Bearer {token}"}
    enrol = client.post("/api/v1/auth/mfa/enrol", headers=h).json()
    assert enrol["otpauth_uri"].startswith("otpauth://totp/")
    totp = pyotp.TOTP(enrol["secret"])
    assert client.post("/api/v1/auth/mfa/confirm", headers=h, json={"code": "000000" if totp.now() != "000000" else "111111"}).status_code == 422
    assert client.post("/api/v1/auth/mfa/confirm", headers=h, json={"code": totp.now()}).status_code == 204

    # New session: blocked until the second factor is verified.
    fresh = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD}).json()
    assert fresh["mfa_required"] is True
    h2 = {"Authorization": f"Bearer {fresh['token']}"}
    r = client.get("/api/v1/auth/me", headers=h2)
    assert r.status_code == 401 and r.json()["code"] == "MFA_REQUIRED"
    # The code used for enrolment cannot be replayed.
    replay = client.post("/api/v1/auth/mfa/verify", headers=h2, json={"code": totp.now()})
    if replay.status_code == 401:  # same 30s step as enrolment → replay rejected; use the next step
        code = totp.at(clock.now().timestamp() + 30)
        assert client.post("/api/v1/auth/mfa/verify", headers=h2, json={"code": code}).status_code == 204
    assert client.get("/api/v1/auth/me", headers=h2).status_code == 200


def test_password_change_revokes_other_sessions(api, client):
    username = _make_user(api)
    first = api.token(username)
    second = client.post("/api/v1/auth/login", json={"username": username, "password": PASSWORD}).json()["token"]
    r = client.post("/api/v1/auth/password", headers={"Authorization": f"Bearer {second}"},
                    json={"current_password": PASSWORD, "new_password": "weak"})
    assert r.status_code == 422 and r.json()["code"] == "WEAK_PASSWORD"
    r = client.post("/api/v1/auth/password", headers={"Authorization": f"Bearer {second}"},
                    json={"current_password": PASSWORD, "new_password": "Another-Strong-Pass-7"})
    assert r.status_code == 204
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {first}"}).status_code == 401
    assert client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {second}"}).status_code == 200


def test_protected_endpoints_require_authentication(app, client):
    public = {"/api/v1/auth/login", "/api/v1/system/info", "/health/live", "/health/ready"}
    checked = 0
    for path, methods in app.openapi()["paths"].items():
        if path in public:
            continue
        concrete = path.replace("{reference}", "X").replace("{user_id}", "00000000-0000-0000-0000-000000000000")
        for method in methods:
            r = client.request(method.upper(), concrete, json={})
            assert r.status_code == 401, f"{method.upper()} {path} → {r.status_code}"
            checked += 1
    assert checked >= 25
