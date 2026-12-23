"""Hypothesis generation and independent verification.

Hypotheses come from three places: Granger-causal precedence in ordered data ("X may cause Y"), strong
associations without a known mechanism ("X and Y are associated"), and knowledge gaps ("entity E probably has
attribute A of about V", estimated from similar entities). Each carries a machine-readable test. When later data
arrives that the hypothesis was not generated from, the test is re-run on that data only: a hypothesis that holds
becomes ``verified``, one that fails with enough data becomes ``rejected``. Nothing here is ever a fact until then.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
from scipy import stats
from sqlalchemy import select

from ..common.hashing import sha256_json
from ..common.ids import utcnow
from ..common.text import normalise_name
from ..infrastructure.database import (
    Database,
    HypothesisRow,
    KGClaimRow,
    KGEdgeRow,
    KGNodeRow,
)
from ..memory.knowledge_graph import KnowledgeGraph, Status
from .relationship_discovery import Relationship, granger_test


@dataclass
class Hypothesis:
    kind: str
    statement: str
    test: dict[str, Any]
    dataset_id: str | None = None
    edge_id: str | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)

    @property
    def id(self) -> str:
        return "h_" + sha256_json({"kind": self.kind, "test": self.test})[:16]


def from_granger(rel: Relationship, dataset_id: str, labels: dict[str, str]) -> Hypothesis:
    a, b = labels.get(rel.a, rel.a), labels.get(rel.b, rel.b)
    lag = rel.details.get("lag")
    return Hypothesis(
        "granger", f"Changes in {a} precede changes in {b} by {lag} step(s) (Granger F-test p={rel.p_value:.2g}); "
                   f"{a} may cause {b}.",
        {"type": "granger", "cause": rel.a, "effect": rel.b, "lag": lag, "direction": 1}, dataset_id,
        evidence=[{"p_value": rel.p_value, "q_value": rel.q_value, "r2_gain": rel.strength, "n": rel.n}])


def from_association(rel: Relationship, dataset_id: str, labels: dict[str, str]) -> Hypothesis:
    a, b = labels.get(rel.a, rel.a), labels.get(rel.b, rel.b)
    sign = 1 if rel.strength >= 0 else -1
    word = "rises" if sign > 0 else "falls"
    return Hypothesis(
        "association", f"{b} {word} with {a} (r={rel.strength:.2f}, q={rel.q_value:.2g}); a causal link or a "
                       f"common cause may exist.",
        {"type": "correlation", "a": rel.a, "b": rel.b, "sign": sign, "min_abs": 0.3}, dataset_id,
        evidence=[{"r": rel.strength, "p_value": rel.p_value, "n": rel.n}])


NON_ENTITY_CONCEPTS = {"variable", "concept", "class", "dataset"}


def knowledge_gaps(db: Database, min_peer_share: float = 0.6, min_peers: int = 4, max_gaps: int = 200,
                   min_shared: int = 2, max_distance: float = 0.35) -> list[Hypothesis]:
    """Entities missing a numeric attribute that most entities of their kind have; the value is estimated from the
    k most similar peers on the attributes they share."""
    with db.session() as s:
        nodes = {n.id: n for n in s.execute(select(KGNodeRow)).scalars()}
        claims = [c for c in s.execute(select(KGClaimRow).where(KGClaimRow.status.in_(
            list(Status.ESTABLISHED | {Status.CONTESTED})))).scalars() if c.canonical_value is not None]
        is_a = [(e.src_id, e.dst_id) for e in s.execute(select(KGEdgeRow).where(
            KGEdgeRow.rel_type == "is_a", KGEdgeRow.status.not_in([Status.REJECTED, Status.SYNTHETIC]))).scalars()]
    values: dict[str, dict[str, float]] = {}
    units_of: dict[str, str | None] = {}
    for c in claims:
        values.setdefault(c.node_id, {}).setdefault(c.attribute, c.canonical_value)
        units_of[c.attribute] = c.canonical_unit
    # Peers are entities of the same class (is_a); entities with no recorded class are compared within the
    # domain of the dataset that introduced them. An alloy is never compared with elements this way.
    classes: dict[str, set[str]] = {}
    for src, dst in is_a:
        classes.setdefault(src, set()).add(dst)
    by_group: dict[str, list[str]] = {}
    for node_id in values:
        node = nodes.get(node_id)
        if node is not None and node.concept in NON_ENTITY_CONCEPTS:
            continue
        if classes.get(node_id):
            for cls in classes[node_id]:
                by_group.setdefault("class:" + cls, []).append(node_id)
            continue
        group = node.attributes_json.get("dataset_group") if node else None
        group = group or (node.datasets_json[0] if node and node.datasets_json else "all")
        by_group.setdefault("domain:" + group, []).append(node_id)
    gaps: list[Hypothesis] = []
    for group, members in by_group.items():
        if len(members) < min_peers:
            continue
        attributes: dict[str, int] = {}
        for m in members:
            for a in values[m]:
                attributes[a] = attributes.get(a, 0) + 1
        common = [a for a, count in attributes.items() if count / len(members) >= min_peer_share]
        for m in members:
            for attribute in common:
                if attribute in values[m]:
                    continue
                peers = [p for p in members if attribute in values[p] and p != m]
                shared = [a for a in values[m] if a != attribute]
                if len(peers) < min_peers - 1 or len(shared) < min_shared:
                    continue

                def overlap(p: str) -> list[str]:
                    return [a for a in shared if a in values[p]]

                def distance(p: str) -> float:
                    diffs = [abs(values[m][a] - values[p][a]) / max(abs(values[m][a]), abs(values[p][a]), 1e-9)
                             for a in overlap(p)]
                    return float(np.mean(diffs)) if diffs else 1.0

                # Only peers that are measured on the same attributes and lie close to the entity count as evidence;
                # with no such peers the estimate would be a guess, so no hypothesis is generated.
                nearest = [p for p in sorted(peers, key=distance) if len(overlap(p)) >= min_shared
                           and distance(p) <= max_distance][:3]
                if len(nearest) < 2:
                    continue
                estimate = float(np.median([values[p][attribute] for p in nearest]))
                label = nodes[m].label if m in nodes else m
                gaps.append(Hypothesis(
                    "gap", f"{label} has no recorded {attribute.replace('_', ' ')}; similar entities suggest about "
                           f"{estimate:.4g} {units_of.get(attribute) or ''}".strip() + ".",
                    {"type": "gap", "node_id": m, "entity": normalise_name(label), "attribute": attribute,
                     "estimate": estimate, "unit": units_of.get(attribute), "tolerance": 0.2},
                    evidence=[{"peers": [nodes[p].label for p in nearest if p in nodes]}]))
                if len(gaps) >= max_gaps:
                    return gaps
    return gaps


class HypothesisStore:
    def __init__(self, db: Database, kg: KnowledgeGraph, alpha: float = 0.01) -> None:
        self.db = db
        self.kg = kg
        self.alpha = alpha

    def add(self, hypothesis: Hypothesis, cycle_id: str | None = None) -> bool:
        with self.kg.session() as s:
            if s.get(HypothesisRow, hypothesis.id) is not None:
                return False
            s.add(HypothesisRow(id=hypothesis.id, kind=hypothesis.kind, statement=hypothesis.statement,
                                edge_id=hypothesis.edge_id, dataset_id=hypothesis.dataset_id, test_json=hypothesis.test,
                                evidence_json=hypothesis.evidence, created_cycle_id=cycle_id, status="open"))
            return True

    def open(self, kind: str | None = None) -> list[HypothesisRow]:
        with self.kg.session() as s:
            q = select(HypothesisRow).where(HypothesisRow.status == "open")
            if kind:
                q = q.where(HypothesisRow.kind == kind)
            return list(s.execute(q).scalars())

    def resolve(self, hypothesis_id: str, status: str, evidence: dict[str, Any], cycle_id: str | None = None) -> None:
        with self.kg.session() as s:
            row = s.get(HypothesisRow, hypothesis_id)
            if row is None or row.status != "open":
                return
            row.status = status
            row.evidence_json = [*row.evidence_json, evidence]
            row.resolved_cycle_id = cycle_id
            row.resolved_at = utcnow()
            edge_id = row.edge_id
        if edge_id:
            self.kg.set_edge_status(edge_id, Status.VERIFIED if status == "verified" else Status.REJECTED,
                                    {"kind": "verification", "statement": f"{status}: {evidence}",
                                     "stats": evidence, "dataset_id": evidence.get("dataset_id")}, cycle_id)
        self.db.audit("engine", f"hypothesis.{status}", hypothesis_id, **evidence)

    def verify_with_series(self, series: dict[str, np.ndarray], dataset_id: str, version_id: str,
                           cycle_id: str | None = None, min_n: int = 30) -> list[dict[str, Any]]:
        """Re-test open Granger and association hypotheses on new records only (independent of the data they were
        generated from)."""
        outcomes = []
        for row in self.open():
            test = row.test_json
            if row.dataset_id and row.dataset_id != dataset_id and test.get("type") != "gap":
                continue
            if test.get("type") == "granger" and test["cause"] in series and test["effect"] in series:
                res = granger_test(series[test["cause"]], series[test["effect"]], max(1, int(test.get("lag", 1))))
                if res is None or res["n"] < min_n:
                    continue
                status = "verified" if res["p_value"] < self.alpha else "rejected"
                evidence = {"dataset_id": dataset_id, "version_id": version_id, "p_value": res["p_value"],
                            "n": res["n"], "test": "granger on new records"}
            elif test.get("type") == "correlation" and test["a"] in series and test["b"] in series:
                a, b = series[test["a"]], series[test["b"]]
                ok = np.isfinite(a) & np.isfinite(b)
                if ok.sum() < min_n or np.std(a[ok]) == 0 or np.std(b[ok]) == 0:
                    continue
                r, p = stats.pearsonr(a[ok], b[ok])
                holds = p < self.alpha and np.sign(r) == test["sign"] and abs(r) >= test.get("min_abs", 0.3)
                status = "verified" if holds else "rejected"
                evidence = {"dataset_id": dataset_id, "version_id": version_id, "r": float(r), "p_value": float(p),
                            "n": int(ok.sum()), "test": "correlation on new records"}
            else:
                continue
            self.resolve(row.id, status, evidence, cycle_id)
            outcomes.append({"hypothesis_id": row.id, "status": status, **evidence})
        return outcomes

    def verify_gaps(self, cycle_id: str | None = None) -> list[dict[str, Any]]:
        """A gap hypothesis is settled once some dataset supplies the attribute it predicted."""
        outcomes = []
        with self.kg.session() as s:
            open_gaps = list(s.execute(select(HypothesisRow).where(HypothesisRow.status == "open",
                                                                   HypothesisRow.kind == "gap")).scalars())
            for row in open_gaps:
                test = row.test_json
                claim = s.execute(select(KGClaimRow).where(KGClaimRow.node_id == test["node_id"],
                                                           KGClaimRow.attribute == test["attribute"],
                                                           KGClaimRow.origin == "original")).scalars().first()
                if claim is None or claim.canonical_value is None:
                    continue
                scale = max(abs(claim.canonical_value), 1e-9)
                error = abs(claim.canonical_value - test["estimate"]) / scale
                status = "verified" if error <= test.get("tolerance", 0.2) else "rejected"
                outcomes.append((row.id, status, {"observed": claim.canonical_value, "estimate": test["estimate"],
                                                  "relative_error": error, "dataset_id": (claim.dataset_ids_json or [None])[0]}))
        for hid, status, evidence in outcomes:
            self.resolve(hid, status, evidence, cycle_id)
        return [{"hypothesis_id": h, "status": st, **ev} for h, st, ev in outcomes]
