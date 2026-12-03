"""Idempotent bootstrap of reference data that every environment needs (not synthetic).

* Synchronises ``iam.permission``, ``iam.role`` and ``iam.role_permission`` with the code catalogue.
* Ensures ISO currencies and the desk structure exist.

Run at every deployment after migrations: ``python -m nexus.cli bootstrap``.
"""

from __future__ import annotations

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from nexus.platform.audit import service as audit
from nexus.platform.iam.models import Permission, Role, RolePermission
from nexus.platform.iam.permissions import PERMISSIONS, ROLES
from nexus.platform.refdata.models import Currency, Desk

CURRENCIES = [
    ("GBP", "Pound sterling", 2), ("USD", "US dollar", 2), ("EUR", "Euro", 2), ("JPY", "Japanese yen", 0),
    ("CHF", "Swiss franc", 2), ("NOK", "Norwegian krone", 2), ("SEK", "Swedish krona", 2), ("CAD", "Canadian dollar", 2),
    ("AUD", "Australian dollar", 2), ("SGD", "Singapore dollar", 2), ("HKD", "Hong Kong dollar", 2),
]

DESKS = [
    ("RATES-LDN", "Rates Trading", "RATES", "LDN"),
    ("FX-LDN", "FX & Emerging Markets", "FX", "LDN"),
    ("COMM-LDN", "Commodities", "COMMODITIES", "LDN"),
    ("EQD-LDN", "Equity Derivatives", "EQUITIES", "LDN"),
    ("CRD-LDN", "Credit Trading", "CREDIT", "LDN"),
    ("SOL-LDN", "Structured Solutions", "STRUCTURED", "LDN"),
    ("COV-LDN", "Corporate & FI Coverage", "COVERAGE", "LDN"),
]


def sync_roles(db: Session) -> dict[str, int]:
    changes = {"permissions": 0, "roles": 0, "grants_added": 0, "grants_removed": 0}
    existing_perms = {p.code: p for p in db.execute(select(Permission)).scalars()}
    for code, (category, description) in PERMISSIONS.items():
        p = existing_perms.get(code)
        if p is None:
            db.add(Permission(code=code, category=category, description=description))
            changes["permissions"] += 1
        elif (p.category, p.description) != (category, description):
            p.category, p.description = category, description
            changes["permissions"] += 1
    db.flush()

    existing_roles = {r.code: r for r in db.execute(select(Role)).scalars()}
    for code, rd in ROLES.items():
        r = existing_roles.get(code)
        if r is None:
            db.add(Role(code=code, name=rd.name, description=rd.description))
            changes["roles"] += 1
        elif (r.name, r.description) != (rd.name, rd.description):
            r.name, r.description = rd.name, rd.description
            changes["roles"] += 1
    db.flush()

    current = {(rp.role_code, rp.permission_code) for rp in db.execute(select(RolePermission)).scalars()}
    wanted = {(code, p) for code, rd in ROLES.items() for p in rd.permissions}
    for role_code, perm in sorted(wanted - current):
        db.add(RolePermission(role_code=role_code, permission_code=perm))
        changes["grants_added"] += 1
    for role_code, perm in sorted(current - wanted):
        db.execute(delete(RolePermission).where(RolePermission.role_code == role_code,
                                                RolePermission.permission_code == perm))
        changes["grants_removed"] += 1
    obsolete = set(existing_perms) - PERMISSIONS.keys()
    if obsolete:
        db.execute(delete(Permission).where(Permission.code.in_(obsolete)))
    db.flush()
    if any(changes.values()) or obsolete:
        audit.record(db, action="system.roles_synchronised", resource_type="role_catalogue",
                     actor_override=(None, "system"), details={**changes, "permissions_removed": sorted(obsolete)})
    return changes


def ensure_reference_data(db: Session) -> None:
    have_ccy = set(db.execute(select(Currency.code)).scalars())
    for code, name, minor in CURRENCIES:
        if code not in have_ccy:
            db.add(Currency(code=code, name=name, minor_units=minor))
    have_desks = set(db.execute(select(Desk.code)).scalars())
    for code, name, asset_class, region in DESKS:
        if code not in have_desks:
            db.add(Desk(code=code, name=name, asset_class=asset_class, region=region))
    db.flush()


def run(db: Session) -> dict[str, int]:
    ensure_reference_data(db)
    return sync_roles(db)
