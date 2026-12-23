"""Authentication of requests and permission checks."""
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import Decimal

from fastapi import Header, Request

from . import crypto
from .config import settings
from .db import transaction
from .errors import DomainError

# Combinations that would let one person both prepare and control the same operation.
CONFLICTING_ROLES = [
    {"PAYMENTS_OPERATOR", "PAYMENTS_SUPERVISOR"}, {"CREDIT_ANALYST", "CREDIT_OFFICER"}, {"ACCOUNTANT", "CHIEF_ACCOUNTANT"},
    {"AML_ANALYST", "HEAD_COMPLIANCE"}, {"DEALER", "HEAD_TREASURY"}, {"IT_ADMIN", "SECURITY_OFFICER"}, {"DEALER", "RISK_ANALYST"},
    {"AUDITOR", "ACCOUNTANT"}, {"AUDITOR", "IT_ADMIN"}, {"AUDITOR", "PAYMENTS_OPERATOR"}, {"ADVISOR", "CREDIT_OFFICER"},
]


@dataclass
class Principal:
    user_id: int
    username: str
    display_name: str = ""
    kind: str = "STAFF"
    customer_id: int | None = None
    locale: str = "pl"
    roles: list[str] = field(default_factory=list)
    permissions: set[str] = field(default_factory=set)
    approval_limit: Decimal = Decimal(0)
    session_id: str | None = None
    stepped_up: bool = False
    ip: str | None = None

    def can(self, permission: str) -> bool:
        return permission in self.permissions


@dataclass
class Ctx:
    user: Principal
    service: str
    request_id: str | None = None
    key: str | None = None  # Idempotency-Key header

    @contextmanager
    def tx(self, readonly=False):
        with transaction(self.user, self.service, self.request_id, readonly) as db:
            yield db

    def idem(self) -> str:
        """Idempotency key, scoped to the user so that keys cannot collide between callers."""
        if not self.key or not 8 <= len(self.key) <= 100:
            raise DomainError("IDEMPOTENCY_KEY_REQUIRED")
        return f"u{self.user.user_id}:{self.key}"


def load_principal(db, user_id: int) -> Principal:
    u = db.need("SELECT id, username, display_name, kind, customer_id, locale FROM iam.users WHERE id=%s", (user_id,))
    roles = db.all("SELECT r.code, r.approval_limit_pln AS lim FROM iam.user_roles ur JOIN iam.roles r ON r.code=ur.role_code WHERE ur.user_id=%s ORDER BY 1", (user_id,))
    perms = db.all("SELECT DISTINCT rp.permission_code AS p FROM iam.user_roles ur JOIN iam.role_permissions rp USING(role_code) WHERE ur.user_id=%s", (user_id,))
    return Principal(user_id=u["id"], username=u["username"], display_name=u["display_name"], kind=u["kind"], customer_id=u["customer_id"],
                     locale=u["locale"], roles=[r["code"] for r in roles], permissions={p["p"] for p in perms},
                     approval_limit=max([r["lim"] for r in roles], default=Decimal(0)))


def authenticate(token: str, ip: str | None = None) -> Principal:
    with transaction() as db:
        s = db.one("""UPDATE iam.sessions s SET last_seen_at = now() FROM iam.users u
            WHERE s.token_hash=%s AND u.id=s.user_id AND u.status='ACTIVE' AND s.revoked_at IS NULL AND s.mfa_verified
              AND s.expires_at > now() AND s.last_seen_at > now() - make_interval(mins => %s)
            RETURNING s.id, s.user_id, COALESCE(s.step_up_until > now(), false) AS stepped""",
                   (crypto.token_hash(token), settings().session_idle_minutes))
        if not s:
            raise DomainError("UNAUTHENTICATED")
        p = load_principal(db, s["user_id"])
        p.session_id, p.stepped_up, p.ip = str(s["id"]), s["stepped"], ip
        return p


def permit(*permissions: str, step_up: bool = False):
    """Route dependency: the caller must hold at least one of `permissions`; `step_up` also needs a fresh MFA code."""

    def dependency(request: Request, authorization: str = Header(default=""), idempotency_key: str = Header(default="")) -> Ctx:
        if not authorization.startswith("Bearer "):
            raise DomainError("UNAUTHENTICATED")
        user = authenticate(authorization[7:], request.client.host if request.client else None)
        request.state.user = user
        if permissions and not any(user.can(p) for p in permissions):
            raise DomainError("FORBIDDEN", required=list(permissions))
        if step_up and not user.stepped_up:
            raise DomainError("STEP_UP_REQUIRED")
        # /api/v1/<service>/...
        parts = request.url.path.split("/")
        return Ctx(user=user, service=parts[3] if len(parts) > 3 else "core", request_id=getattr(request.state, "request_id", None),
                   key=idempotency_key or None)

    dependency.permissions = permissions  # inspected by the permission-coverage test
    return dependency
