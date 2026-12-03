"""Identity and access: authentication, sessions, MFA, user administration."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from nexus.core import clock, crypto
from nexus.core.config import get_settings
from nexus.core.context import Actor
from nexus.core.errors import Conflict, Forbidden, NotFound, SegregationOfDuties, Unauthenticated, ValidationFailed
from nexus.platform.audit import service as audit
from nexus.platform.iam import security
from nexus.platform.iam.models import Role, RolePermission, User, UserRole, UserSession
from nexus.platform.iam.permissions import ROLES, sod_conflicts
from nexus.platform.search.service import like_pattern

GENERIC_LOGIN_FAILURE = "Sign-in failed. Check your credentials; repeated failures lock the account temporarily."
_LAST_SEEN_RESOLUTION = timedelta(seconds=60)


@dataclass
class LoginResult:
    user: User
    session: UserSession
    token: str
    mfa_required: bool


def csrf_token_for(session: UserSession) -> str:
    return crypto.hmac_hex(session.token_hash, "csrf")[:40]


def get_user(db: Session, user_id: uuid.UUID) -> User:
    user = db.get(User, user_id)
    if user is None:
        raise NotFound("User not found")
    return user


def find_by_login(db: Session, login: str) -> User | None:
    login = login.strip().lower()
    return db.execute(select(User).where(or_(User.username == login, User.email == login))).scalar_one_or_none()


def permissions_of(db: Session, user_id: uuid.UUID) -> frozenset[str]:
    rows = db.execute(
        select(RolePermission.permission_code)
        .join(UserRole, UserRole.role_code == RolePermission.role_code)
        .where(UserRole.user_id == user_id)
    ).scalars()
    return frozenset(rows)


def build_actor(db: Session, user: User, session: UserSession | None) -> Actor:
    return Actor(
        user_id=user.id,
        username=user.username,
        full_name=user.full_name,
        session_id=session.id if session else None,
        permissions=permissions_of(db, user.id),
        roles=frozenset(user.role_codes),
        desk_id=user.desk_id,
        region=user.region,
    )


def users_with_permission(db: Session, permission: str) -> list[uuid.UUID]:
    return list(
        db.execute(
            select(User.id)
            .join(UserRole, UserRole.user_id == User.id)
            .join(RolePermission, RolePermission.role_code == UserRole.role_code)
            .where(RolePermission.permission_code == permission, User.is_active.is_(True))
            .distinct()
        ).scalars()
    )


# --- Authentication -------------------------------------------------------------------------------------------

def authenticate(db: Session, login: str, password: str, *, ip: str | None, user_agent: str | None) -> LoginResult:
    """Verify credentials and open a session.

    On failure the failed-attempt counter and the audit entry are committed *before* raising, so they survive
    the request rollback.
    """
    s = get_settings()
    user = find_by_login(db, login)
    now = clock.now()

    def fail(reason: str) -> Unauthenticated:
        audit.record(
            db, action="auth.login", resource_type="user", resource_id=user.id if user else None,
            outcome="FAILURE", details={"login": login[:64], "reason": reason},
            actor_override=(user.id if user else None, user.username if user else None),
        )
        db.commit()
        return Unauthenticated(GENERIC_LOGIN_FAILURE, code="INVALID_CREDENTIALS")

    if user is None:
        security.verify_password(None, password)  # equalise timing
        raise fail("unknown_user")
    if user.locked_until and user.locked_until > now:
        raise fail("locked")
    if not user.is_active:
        security.verify_password(user.password_hash, password)
        raise fail("inactive")
    if not security.verify_password(user.password_hash, password):
        user.failed_login_count += 1
        if user.failed_login_count >= s.max_failed_logins:
            user.locked_until = now + timedelta(minutes=s.lockout_minutes)
            user.failed_login_count = 0
            raise fail("bad_password_locked")
        raise fail("bad_password")

    user.failed_login_count = 0
    user.locked_until = None
    user.last_login_at = now
    if security.needs_rehash(user.password_hash):
        user.password_hash = security.hash_password(password)
    session, token = create_session(db, user, ip=ip, user_agent=user_agent)
    audit.record(
        db, action="auth.login", resource_type="user", resource_id=user.id, resource_ref=user.username,
        details={"mfa_required": user.mfa_enabled}, actor_override=(user.id, user.username),
    )
    return LoginResult(user, session, token, mfa_required=user.mfa_enabled)


def create_session(db: Session, user: User, *, ip: str | None, user_agent: str | None) -> tuple[UserSession, str]:
    s = get_settings()
    token = crypto.new_token()
    now = clock.now()
    session = UserSession(
        token_hash=crypto.sha256_hex(token), user_id=user.id, created_at=now, last_seen_at=now,
        expires_at=now + timedelta(hours=s.session_absolute_hours), mfa_verified=False,
        ip=ip, user_agent=(user_agent or "")[:255],
    )
    db.add(session)
    db.flush()
    return session, token


def resolve_session(db: Session, token: str) -> tuple[UserSession, User]:
    s = get_settings()
    session = db.execute(
        select(UserSession).where(UserSession.token_hash == crypto.sha256_hex(token))
    ).scalar_one_or_none()
    now = clock.now()
    if session is None or session.revoked_at is not None:
        raise Unauthenticated("Session is not valid", code="SESSION_INVALID")
    if session.expires_at <= now:
        raise Unauthenticated("Session has expired", code="SESSION_EXPIRED")
    if session.last_seen_at + timedelta(minutes=s.session_idle_minutes) <= now:
        session.revoked_at, session.revoked_reason = now, "IDLE_TIMEOUT"
        db.commit()
        raise Unauthenticated("Session timed out due to inactivity", code="SESSION_EXPIRED")
    user = db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise Unauthenticated("Account is not active", code="SESSION_INVALID")
    if now - session.last_seen_at >= _LAST_SEEN_RESOLUTION:
        session.last_seen_at = now
    return session, user


def logout(db: Session, session: UserSession, actor: Actor) -> None:
    session.revoked_at, session.revoked_reason = clock.now(), "LOGOUT"
    audit.record(db, action="auth.logout", resource_type="user", resource_id=actor.user_id, actor=actor)


def revoke_all_sessions(db: Session, user_id: uuid.UUID, reason: str, *, except_session: uuid.UUID | None = None) -> int:
    sessions = db.execute(
        select(UserSession).where(UserSession.user_id == user_id, UserSession.revoked_at.is_(None))
    ).scalars().all()
    n = 0
    for sess in sessions:
        if sess.id != except_session:
            sess.revoked_at, sess.revoked_reason = clock.now(), reason
            n += 1
    return n


def change_password(db: Session, actor: Actor, current: str, new: str) -> None:
    user = get_user(db, actor.user_id)
    if not security.verify_password(user.password_hash, current):
        audit.record_failure(action="auth.password_change", resource_type="user", resource_id=user.id,
                             outcome="FAILURE", actor=actor, details={"reason": "bad_current_password"})
        raise ValidationFailed("Current password is incorrect", code="INVALID_CURRENT_PASSWORD")
    problems = security.password_problems(new, username=user.username)
    if problems:
        raise ValidationFailed("New password " + "; ".join(problems), code="WEAK_PASSWORD")
    user.password_hash = security.hash_password(new)
    user.password_changed_at = clock.now()
    revoked = revoke_all_sessions(db, user.id, "PASSWORD_CHANGED", except_session=actor.session_id)
    audit.record(db, action="auth.password_change", resource_type="user", resource_id=user.id, actor=actor,
                 details={"other_sessions_revoked": revoked})


# --- MFA ------------------------------------------------------------------------------------------------------

def begin_mfa_enrolment(db: Session, actor: Actor) -> tuple[str, str]:
    user = get_user(db, actor.user_id)
    if user.mfa_enabled:
        raise Conflict("MFA is already enabled", code="MFA_ALREADY_ENABLED")
    secret = security.new_totp_secret()
    user.mfa_pending_secret_enc = crypto.encrypt_field(secret)
    audit.record(db, action="auth.mfa_enrolment_started", resource_type="user", resource_id=user.id, actor=actor)
    return secret, security.totp_uri(secret, user.email, get_settings().mfa_issuer)


def confirm_mfa_enrolment(db: Session, actor: Actor, session: UserSession, code: str) -> None:
    user = get_user(db, actor.user_id)
    if not user.mfa_pending_secret_enc:
        raise Conflict("No MFA enrolment in progress", code="MFA_NOT_PENDING")
    secret = crypto.decrypt_field(user.mfa_pending_secret_enc)
    step = security.verify_totp(secret, code, last_used_step=None, at_time=clock.now().timestamp())
    if step is None:
        raise ValidationFailed("Invalid verification code", code="MFA_CODE_INVALID")
    user.mfa_secret_enc, user.mfa_pending_secret_enc = user.mfa_pending_secret_enc, None
    user.mfa_enabled, user.mfa_last_used_step = True, step
    session.mfa_verified = True
    audit.record(db, action="auth.mfa_enabled", resource_type="user", resource_id=user.id, actor=actor)


def verify_mfa(db: Session, user: User, session: UserSession, code: str) -> None:
    if not user.mfa_enabled or not user.mfa_secret_enc:
        raise Conflict("MFA is not enabled for this account", code="MFA_NOT_ENABLED")
    secret = crypto.decrypt_field(user.mfa_secret_enc)
    step = security.verify_totp(secret, code, last_used_step=user.mfa_last_used_step, at_time=clock.now().timestamp())
    if step is None:
        audit.record(db, action="auth.mfa_verify", resource_type="user", resource_id=user.id, outcome="FAILURE",
                     actor_override=(user.id, user.username))
        db.commit()
        raise Unauthenticated("Invalid verification code", code="MFA_CODE_INVALID")
    user.mfa_last_used_step = step
    session.mfa_verified = True
    audit.record(db, action="auth.mfa_verify", resource_type="user", resource_id=user.id,
                 actor_override=(user.id, user.username))


# --- Administration -------------------------------------------------------------------------------------------

def list_users(db: Session, *, q: str | None = None, include_inactive: bool = True) -> list[User]:
    stmt = select(User)
    if q:
        like = like_pattern(q.lower())
        stmt = stmt.where(or_(func.lower(User.full_name).like(like), User.username.like(like), User.email.like(like)))
    if not include_inactive:
        stmt = stmt.where(User.is_active.is_(True))
    return list(db.execute(stmt.order_by(User.full_name)).scalars())


def directory(db: Session, *, role: str | None = None, q: str | None = None) -> list[User]:
    """Active staff for pickers (e.g. relationship manager). Exposes no credentials, contact or lock state."""
    stmt = select(User).where(User.is_active.is_(True))
    if role:
        if role not in ROLES:
            raise ValidationFailed(f"Unknown role {role}", code="UNKNOWN_ROLE")
        stmt = stmt.where(User.role_links.any(UserRole.role_code == role))
    if q:
        like = like_pattern(q.lower())
        stmt = stmt.where(or_(func.lower(User.full_name).like(like), User.username.like(like)))
    return list(db.execute(stmt.order_by(User.full_name).limit(200)).scalars())


def list_roles(db: Session) -> list[Role]:
    return list(db.execute(select(Role).order_by(Role.code)).scalars())


def _check_roles(role_codes: set[str]) -> None:
    unknown = role_codes - ROLES.keys()
    if unknown:
        raise ValidationFailed(f"Unknown roles: {', '.join(sorted(unknown))}", code="UNKNOWN_ROLE")
    conflicts = sod_conflicts(role_codes)
    if conflicts:
        raise SegregationOfDuties("Role combination violates segregation of duties: " + "; ".join(conflicts),
                                  extra={"conflicts": conflicts})


def create_user(
    db: Session, actor: Actor, *, username: str, email: str, full_name: str, password: str,
    roles: set[str], job_title: str | None = None, desk_id: uuid.UUID | None = None, region: str | None = None,
    is_synthetic: bool = False,
) -> User:
    username, email = username.strip().lower(), email.strip().lower()
    if db.execute(select(User.id).where(or_(User.username == username, User.email == email))).first():
        raise Conflict("Username or email already exists", code="USER_EXISTS")
    problems = security.password_problems(password, username=username)
    if problems:
        raise ValidationFailed("Password " + "; ".join(problems), code="WEAK_PASSWORD")
    _check_roles(roles)
    user = User(
        username=username, email=email, full_name=full_name, job_title=job_title, desk_id=desk_id, region=region,
        password_hash=security.hash_password(password), is_synthetic=is_synthetic,
        created_at=clock.now(), updated_at=clock.now(), password_changed_at=clock.now(),
    )
    db.add(user)
    db.flush()
    for code in sorted(roles):
        db.add(UserRole(user_id=user.id, role_code=code, granted_by=actor.user_id, granted_at=clock.now()))
    db.flush()
    db.refresh(user)
    audit.record(db, action="admin.user_created", resource_type="user", resource_id=user.id, resource_ref=username,
                 actor=actor, details={"roles": sorted(roles), "desk_id": str(desk_id) if desk_id else None})
    return user


def set_user_roles(db: Session, actor: Actor, user_id: uuid.UUID, roles: set[str]) -> User:
    if user_id == actor.user_id:
        audit.record_failure(action="admin.user_roles_changed", resource_type="user", resource_id=user_id,
                             actor=actor, details={"reason": "self_assignment"})
        raise SegregationOfDuties("You cannot change your own roles", code="SELF_ROLE_CHANGE")
    user = get_user(db, user_id)
    _check_roles(roles)
    before = sorted(user.role_codes)
    for link in list(user.role_links):
        if link.role_code not in roles:
            user.role_links.remove(link)
    for code in sorted(roles - user.role_codes):
        user.role_links.append(UserRole(user_id=user.id, role_code=code, granted_by=actor.user_id, granted_at=clock.now()))
    user.updated_at = clock.now()
    db.flush()
    revoke_all_sessions(db, user.id, "ROLES_CHANGED")
    audit.record(db, action="admin.user_roles_changed", resource_type="user", resource_id=user.id,
                 resource_ref=user.username, actor=actor, details={"before": before, "after": sorted(roles)})
    return user


def update_user(db: Session, actor: Actor, user_id: uuid.UUID, changes: dict) -> User:
    user = get_user(db, user_id)
    if user_id == actor.user_id and changes.get("is_active") is False:
        raise Forbidden("You cannot deactivate your own account", code="SELF_DEACTIVATION")
    diff = {}
    for field in ("full_name", "job_title", "desk_id", "region", "is_active"):
        if field in changes and getattr(user, field) != changes[field]:
            diff[field] = {"from": str(getattr(user, field)), "to": str(changes[field])}
            setattr(user, field, changes[field])
    if not diff:
        return user
    user.updated_at = clock.now()
    if changes.get("is_active") is False:
        revoke_all_sessions(db, user.id, "DEACTIVATED")
    if changes.get("is_active") is True:
        user.locked_until, user.failed_login_count = None, 0
    audit.record(db, action="admin.user_updated", resource_type="user", resource_id=user.id,
                 resource_ref=user.username, actor=actor, details=diff)
    return user


def user_names(db: Session, user_ids: set[uuid.UUID | None]) -> dict[uuid.UUID, str]:
    ids_ = {i for i in user_ids if i is not None}
    if not ids_:
        return {}
    return dict(db.execute(select(User.id, User.full_name).where(User.id.in_(ids_))).all())


def search_provider(db: Session, actor: Actor, q: str, limit: int):
    from nexus.platform.search.service import SearchHit

    return [SearchHit("user", str(u.id), u.username, u.full_name, f"{u.job_title or ''} · {', '.join(sorted(u.role_codes))}",
                      f"/admin?user={u.username}") for u in list_users(db, q=q)[:limit]]
