"""Transparent carrier performance score.

Measured operational facts carry most of the weight; reviews count only when they come
from a verified company that was party to a completed shipment. A small prior keeps one
good or bad delivery from deciding a new carrier's ranking.
"""

import uuid
from collections.abc import Collection

from pydantic import BaseModel
from sqlalchemy import text
from sqlalchemy.orm import Session

WEIGHTS = {
    "delivery_punctuality": 30,
    "collection_punctuality": 15,
    "cancellation": 15,
    "damage": 15,
    "documentation": 10,
    "reviews": 15,
}
PRIOR_SHARE = 0.75
PRIOR_SHIPMENTS = 5


class Performance(BaseModel):
    """Shares are 0-1 and already include the prior; `score` is 0-100."""

    score: float
    shipments: int
    reviews: int
    components: dict[str, float]
    weights: dict[str, int] = WEIGHTS


_FACTS = text("""
WITH facts AS (
  SELECT s.carrier_id,
         count(*) FILTER (WHERE s.delivered_at IS NOT NULL) AS delivered,
         count(*) FILTER (WHERE s.delivered_at <= s.scheduled_delivery + interval '30 minutes') AS on_time,
         count(*) FILTER (WHERE s.collected_at IS NOT NULL) AS collected,
         count(*) FILTER (WHERE s.collected_at <= s.scheduled_collection + interval '60 minutes') AS collected_on_time,
         count(*) AS contracts,
         count(*) FILTER (WHERE s.status = 'cancelled' AND EXISTS (
             SELECT 1 FROM shipment_events e WHERE e.shipment_id = s.id AND e.status = 'cancelled'
               AND e.actor_company_id = s.carrier_id)) AS cancelled,
         count(*) FILTER (WHERE s.delivered_at IS NOT NULL AND EXISTS (
             SELECT 1 FROM transport_documents d WHERE d.shipment_id = s.id AND d.kind = 'pod'
               AND d.created_at <= s.delivered_at + interval '48 hours')) AS documented
  FROM shipments s WHERE s.carrier_id = ANY(:ids) GROUP BY s.carrier_id),
reviews AS (
  SELECT r.subject_id, count(*) AS n, count(*) FILTER (WHERE r.damage_reported) AS damaged,
         avg((r.reliability + r.punctuality + r.communication + r.documentation) / 20.0) AS share
  FROM carrier_ratings r
  JOIN companies c ON c.id = r.reviewer_id AND c.verification = 'verified'
  JOIN shipments s ON s.id = r.shipment_id AND s.status = 'completed' AND s.carrier_id = r.subject_id
  WHERE r.subject_id = ANY(:ids) GROUP BY r.subject_id)
SELECT i.id, coalesce(f.delivered,0) delivered, coalesce(f.on_time,0) on_time, coalesce(f.collected,0) collected,
       coalesce(f.collected_on_time,0) collected_on_time, coalesce(f.contracts,0) contracts,
       coalesce(f.cancelled,0) cancelled, coalesce(f.documented,0) documented,
       coalesce(r.n,0) reviews, coalesce(r.damaged,0) damaged, coalesce(r.share,0) review_share
FROM unnest(CAST(:ids AS uuid[])) AS i(id)
LEFT JOIN facts f ON f.carrier_id = i.id LEFT JOIN reviews r ON r.subject_id = i.id
""")


def _share(good: float, total: float) -> float:
    return (good + PRIOR_SHARE * PRIOR_SHIPMENTS) / (total + PRIOR_SHIPMENTS)


def performance(db: Session, carrier_ids: Collection[uuid.UUID]) -> dict[uuid.UUID, Performance]:
    if not carrier_ids:
        return {}
    db.flush()
    result = {}
    for r in db.execute(_FACTS, {"ids": list(carrier_ids)}):
        parts = {
            "delivery_punctuality": _share(r.on_time, r.delivered),
            "collection_punctuality": _share(r.collected_on_time, r.collected),
            "cancellation": _share(r.contracts - r.cancelled, r.contracts),
            "damage": _share(r.reviews - r.damaged, r.reviews),
            "documentation": _share(r.documented, r.delivered),
            "reviews": _share(float(r.review_share) * r.reviews, r.reviews),
        }
        result[r.id] = Performance(
            score=round(sum(WEIGHTS[k] * v for k, v in parts.items()), 1),
            shipments=r.contracts,
            reviews=r.reviews,
            components={k: round(v, 3) for k, v in parts.items()},
        )
    return result
