"""Transaction data-access policy (ABAC).

A user may see a transaction when:
* they hold ``transaction.read_all``, or hold ``transaction.read`` and the transaction is on their desk or they
  own it; **and**
* they may see the client (information barrier, see ``crm.policy``).

``can_read`` (Python, single record) and ``visible_condition`` (SQL, lists/aggregates) must agree; the
integration tests check both paths against the same fixtures.
"""

from __future__ import annotations

from sqlalchemy import ColumnElement, Select, and_, false, or_, select, true

from nexus.core.context import Actor
from nexus.modules.crm import policy as client_policy
from nexus.modules.crm.models import LegalEntity
from nexus.modules.deal.models import Transaction


def can_read(actor: Actor, txn: Transaction, client: LegalEntity) -> bool:
    if actor.has("transaction.read_all"):
        scoped = True
    elif actor.has("transaction.read"):
        scoped = txn.owner_id == actor.user_id or (actor.desk_id is not None and txn.desk_id == actor.desk_id)
    else:
        scoped = False
    return scoped and client_policy.can_read(actor, client)


def visible_condition(actor: Actor) -> ColumnElement[bool]:
    """Condition over Transaction joined to LegalEntity (callers must join the client)."""
    if actor.has("transaction.read_all"):
        scope = true()
    elif actor.has("transaction.read"):
        scope = or_(Transaction.owner_id == actor.user_id,
                    Transaction.desk_id == actor.desk_id if actor.desk_id is not None else false())
    else:
        scope = false()
    return and_(scope, client_policy.visible_condition(actor))


def visible_ids(actor: Actor) -> Select:
    return select(Transaction.id).join(LegalEntity, LegalEntity.id == Transaction.client_id).where(visible_condition(actor))
