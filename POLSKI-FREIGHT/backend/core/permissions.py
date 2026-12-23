"""Role catalogue. Seeded into the roles/permissions tables by `sync_roles`."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from backend.core.models import CompanyKind, Permission, Role

_MARKET = {
    "market:read",
    "pricing:use",
    "routes:plan",
    "analytics:read",
    "shipments:read",
    "documents:write",
    "disputes:open",
    "company:read",
}
_SHIPPER = _MARKET | {"cargo:write", "offers:award", "reviews:write", "customs:write", "locations:write"}
_CARRIER = _MARKET | {
    "capacity:write",
    "offers:submit",
    "shipments:dispatch",
    "shipments:status",
    "fleet:read",
    "fleet:write",
    "drivers:read",
    "drivers:write",
    "reviews:write",
    "locations:write",
}
_FINANCE = {"finance:read", "finance:write"}
_ADMIN = {"company:write", "matching:rules"}

ROLES: dict[str, set[str]] = {
    "shipper_manager": _SHIPPER | _FINANCE | _ADMIN,
    "carrier_manager": _CARRIER | _FINANCE | _ADMIN,
    "forwarder_manager": _SHIPPER | _CARRIER | _FINANCE | _ADMIN,
    "dispatcher": _CARRIER - {"reviews:write"},
    "driver": {"shipments:read", "shipments:status", "documents:write", "duty:own"},
    "warehouse_manager": {"warehouse:read", "warehouse:write", "shipments:read", "company:read", "locations:write"},
    "finance": _FINANCE | {"shipments:read", "company:read", "analytics:read", "pricing:use"},
    "platform_admin": {
        "platform:admin",
        "market:read",
        "analytics:read",
        "pricing:use",
        "routes:plan",
        "company:read",
        "shipments:read",
        "finance:read",
    },
}

# Roles a company of each kind may hand out, and the role its first user receives.
OWNER_ROLE = {
    CompanyKind.shipper: "shipper_manager",
    CompanyKind.carrier: "carrier_manager",
    CompanyKind.forwarder: "forwarder_manager",
    CompanyKind.warehouse: "warehouse_manager",
    CompanyKind.port: "warehouse_manager",
    CompanyKind.rail_operator: "carrier_manager",
}
ASSIGNABLE = {
    CompanyKind.shipper: {"shipper_manager", "finance", "warehouse_manager"},
    CompanyKind.carrier: {"carrier_manager", "dispatcher", "driver", "finance"},
    CompanyKind.forwarder: {"forwarder_manager", "dispatcher", "driver", "finance", "warehouse_manager"},
    CompanyKind.warehouse: {"warehouse_manager", "finance"},
    CompanyKind.port: {"warehouse_manager", "finance"},
    CompanyKind.rail_operator: {"carrier_manager", "dispatcher", "driver", "finance"},
    CompanyKind.platform: {"platform_admin"},
}


def sync_roles(db: Session) -> dict[str, Role]:
    permissions = {p.code: p for p in db.scalars(select(Permission))}
    for code in sorted(set().union(*ROLES.values()) - permissions.keys()):
        permissions[code] = Permission(code=code)
        db.add(permissions[code])
    roles = {r.code: r for r in db.scalars(select(Role))}
    for code, wanted in ROLES.items():
        role = roles.setdefault(code, Role(code=code))
        role.permissions = [permissions[p] for p in sorted(wanted)]
        db.add(role)
    db.flush()
    return roles
