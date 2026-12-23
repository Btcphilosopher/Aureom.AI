"""Users, sessions, multi-factor authentication and role assignment."""
import secrets
import time

from ...shared import approvals, crypto
from ...shared.auth import CONFLICTING_ROLES
from ...shared.config import settings
from ...shared.db import Db, transaction
from ...shared.errors import DomainError
from ...shared.events import rate_limit


def login(username: str, password: str, code: str | None, ip: str | None, user_agent: str | None) -> dict:
    username = username.strip().lower()
    rate_limit(f"login:{ip}", 300, 60)  # a whole branch can share one address; the limits below protect the single user
    rate_limit(f"login-user:{username}", 10, 60)
    failure = None
    with transaction(service="identity") as db:  # commits even when the login fails, so that attempts are counted
        u = db.one("SELECT * FROM iam.users WHERE username=%s FOR UPDATE", (username,))
        if u and u["locked_until"] and db.val("SELECT %s > now()", (u["locked_until"],)):
            raise DomainError("USER_LOCKED")
        ok = crypto.verify_password(u["password_hash"] if u else None, password) and u["status"] == "ACTIVE" and u["kind"] != "SYSTEM"
        step = None
        if ok and u["mfa_enabled"]:
            if not code:
                return {"mfa_required": True}
            step = crypto.totp_match(crypto.decrypt(u["mfa_secret_enc"], "mfa"), code, u["mfa_last_step"])
            ok = step is not None
        if not ok:
            if u:
                n = u["failed_logins"] + 1
                db.exec("""UPDATE iam.users SET failed_logins=%s, locked_until = CASE WHEN %s THEN now() + make_interval(mins => %s) END WHERE id=%s""",
                        (0 if n >= settings().max_failed_logins else n, n >= settings().max_failed_logins, settings().lockout_minutes, u["id"]))
            db.audit("login.failed", "user", username, ip=ip)
            failure = DomainError("BAD_CREDENTIALS")
        else:
            token, hashed = crypto.new_token()
            s = db.one("""INSERT INTO iam.sessions(token_hash, user_id, expires_at, mfa_verified, ip, user_agent)
                VALUES (%s,%s, now() + make_interval(mins => %s), %s, %s, %s) RETURNING id, expires_at""",
                       (hashed, u["id"], settings().session_minutes if u["mfa_enabled"] else 10, u["mfa_enabled"], ip, (user_agent or "")[:200]))
            db.exec("UPDATE iam.users SET failed_logins=0, locked_until=NULL, last_login_at=now(), mfa_last_step=COALESCE(%s, mfa_last_step) WHERE id=%s", (step, u["id"]))
            db.audit("login.succeeded", "user", username, session=str(s["id"]), ip=ip)
            if not u["mfa_enabled"]:  # the session is unusable until an authenticator has been enrolled
                secret = crypto.new_totp_secret()
                db.exec("UPDATE iam.users SET mfa_secret_enc=%s WHERE id=%s", (crypto.encrypt(secret, "mfa"), u["id"]))
                return {"enrol": True, "token": token, "secret": secret, "uri": f"otpauth://totp/Bank%20Polski:{username}?secret={secret}&issuer=Bank%20Polski"}
            return {"token": token, "expires_at": s["expires_at"]}
    raise failure


def enrol_mfa(token: str, code: str) -> dict:
    rate_limit(f"enrol:{crypto.token_hash(token)[:16]}", 5, 60)
    with transaction(service="identity") as db:
        s = db.one("""SELECT s.id, u.id AS user_id, u.username, u.mfa_secret_enc FROM iam.sessions s JOIN iam.users u ON u.id=s.user_id
            WHERE s.token_hash=%s AND s.expires_at > now() AND s.revoked_at IS NULL AND NOT u.mfa_enabled AND u.mfa_secret_enc IS NOT NULL FOR UPDATE""", (crypto.token_hash(token),))
        if not s:
            raise DomainError("UNAUTHENTICATED")
        step = crypto.totp_match(crypto.decrypt(s["mfa_secret_enc"], "mfa"), code, None)
        if step is None:
            raise DomainError("BAD_CREDENTIALS")
        db.exec("UPDATE iam.users SET mfa_enabled=true, mfa_last_step=%s WHERE id=%s", (step, s["user_id"]))
        db.exec("UPDATE iam.sessions SET mfa_verified=true, expires_at=now() + make_interval(mins => %s) WHERE id=%s", (settings().session_minutes, s["id"]))
        db.audit("mfa.enrolled", "user", s["username"])
        return {"token": token}


def step_up(db: Db, code: str) -> dict:
    rate_limit(f"stepup:{db.user_id}", 5, 60)
    u = db.need("SELECT mfa_secret_enc, mfa_last_step FROM iam.users WHERE id=%s FOR UPDATE", (db.user_id,))
    step = crypto.totp_match(crypto.decrypt(u["mfa_secret_enc"], "mfa"), code, u["mfa_last_step"])
    if step is None:
        raise DomainError("BAD_CREDENTIALS")
    db.exec("UPDATE iam.users SET mfa_last_step=%s WHERE id=%s", (step, db.user_id))
    until = db.val("UPDATE iam.sessions SET step_up_until = now() + make_interval(mins => %s) WHERE id=%s RETURNING step_up_until",
                   (settings().step_up_minutes, db.user.session_id))
    db.audit("mfa.step_up", "user", db.user.username)
    return {"valid_until": until}


def development_code(username: str) -> dict:
    """Current authenticator code of a synthetic user. Exists only outside production."""
    if settings().is_production:
        raise DomainError("NOT_FOUND")
    with transaction() as db:
        u = db.need("SELECT mfa_secret_enc, mfa_last_step, mfa_enabled FROM iam.users WHERE username=%s", (username.lower(),))
        if not u["mfa_enabled"]:
            return {"code": None}
        step = max(int(time.time()) // 30, (u["mfa_last_step"] or 0) + 1)
        return {"code": crypto.totp_at(crypto.decrypt(u["mfa_secret_enc"], "mfa"), step), "wait": max(0, (step - 1) * 30 - int(time.time()))}


def create_user(db: Db, username: str, display_name: str, kind: str, password: str | None, customer_id=None, locale="pl", mfa_secret: str | None = None) -> dict:
    initial = password or f"Bp-{secrets.token_urlsafe(12)}9a"
    u = db.insert("iam.users", username=username.lower(), display_name=display_name, kind=kind, customer_id=customer_id, locale=locale,
                  password_hash=crypto.hash_password(initial), mfa_secret_enc=crypto.encrypt(mfa_secret, "mfa"), mfa_enabled=mfa_secret is not None)
    db.audit("user.created", "user", u["id"], username=username, kind=kind)
    return {"id": u["id"], "username": u["username"], "initial_password": None if password else initial}


def check_role_conflicts(roles: set[str]):
    for pair in CONFLICTING_ROLES:
        if pair <= roles:
            raise DomainError("ROLE_CONFLICT", roles=sorted(pair))


def set_roles_request(db: Db, user_id: int, roles: list[str]) -> dict:
    u = db.need("SELECT username, kind FROM iam.users WHERE id=%s", (user_id,))
    if user_id == db.user_id:
        raise DomainError("FOUR_EYES_VIOLATION")
    known = db.all("SELECT code FROM iam.roles WHERE code = ANY(%s) AND audience=%s", (roles, u["kind"]))
    if len(known) != len(set(roles)):
        raise DomainError("VALIDATION", field="roles")
    check_role_conflicts(set(roles))
    return approvals.request(db, "identity.set_roles", "user", user_id, f"{u['username']}: {', '.join(roles) or '—'}", "iam.approve", payload={"roles": roles})


@approvals.operation("identity.set_roles")
def _apply_roles(db: Db, req: dict):
    user_id = int(req["entity_id"])
    before = [r["role_code"] for r in db.all("SELECT role_code FROM iam.user_roles WHERE user_id=%s ORDER BY 1", (user_id,))]
    assign_roles(db, user_id, req["payload"]["roles"], req["requested_by"])
    db.exec("UPDATE iam.sessions SET revoked_at=now(), revoked_by=%s WHERE user_id=%s AND revoked_at IS NULL", (db.user_id, user_id))
    db.audit("user.roles_changed", "user", user_id, before=before, after=req["payload"]["roles"])


def assign_roles(db: Db, user_id: int, roles: list[str], granted_by=None):
    check_role_conflicts(set(roles))
    db.exec("DELETE FROM iam.user_roles WHERE user_id=%s", (user_id,))
    db.many("INSERT INTO iam.user_roles(user_id, role_code, granted_by) VALUES (%s,%s,%s)", [(user_id, r, granted_by) for r in roles])
