"""Client data-access policy (ABAC).

Information barrier: a client flagged ``is_restricted`` is visible only to holders of
``client.read_restricted`` and to its covering relationship manager. Everyone else gets 404 (the record's
existence is itself sensitive).
"""

from __future__ import annotations

import re

from sqlalchemy import ColumnElement, or_, true

from nexus.core.context import Actor
from nexus.modules.crm.models import LegalEntity


def can_read(actor: Actor, client: LegalEntity) -> bool:
    if not actor.has("client.read") and not actor.has("transaction.read"):
        return False
    if client.is_restricted and not actor.has("client.read_restricted"):
        return client.relationship_manager_id == actor.user_id
    return True


def visible_condition(actor: Actor) -> ColumnElement[bool]:
    if actor.has("client.read_restricted"):
        return true()
    return or_(LegalEntity.is_restricted.is_(False), LegalEntity.relationship_manager_id == actor.user_id)


_LEI_RE = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")


def lei_is_valid(lei: str) -> bool:
    """ISO 17442: 18 alphanumerics + 2 check digits; the numeric conversion mod 97 must equal 1."""
    if not _LEI_RE.fullmatch(lei):
        return False
    digits = "".join(str(int(c, 36)) for c in lei)
    return int(digits) % 97 == 1


def lei_with_check_digits(base18: str) -> str:
    base18 = base18.upper()
    if not re.fullmatch(r"[A-Z0-9]{18}", base18):
        raise ValueError("LEI base must be 18 alphanumeric characters")
    digits = "".join(str(int(c, 36)) for c in base18 + "00")
    return f"{base18}{98 - int(digits) % 97:02d}"
