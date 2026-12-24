"""Knowledge synthesis: extraction, entity resolution, statistical relationships, hypotheses, and the separation of
established facts, associations, hypotheses and contradictions."""

from __future__ import annotations

from typing import Any

import numpy as np
import pyarrow as pa

from genii_continual.infrastructure.database import Database
from genii_continual.ingestion.schema_detector import detect_schema
from genii_continual.memory.knowledge_graph import KnowledgeGraph, Status
from genii_continual.synthesis.entity_resolution import (
    EntityResolver,
    similarity,
    spelling_key,
)
from genii_continual.synthesis.knowledge_extractor import KnowledgeExtractor
from genii_continual.synthesis.ontology import Ontology
from genii_continual.synthesis.relationship_discovery import (
    benjamini_hochberg,
    correlations,
    granger_test,
)


def _kg(tmp_path: Any) -> KnowledgeGraph:
    db = Database(f"sqlite:///{tmp_path}/kg.db")
    db.create_all()
    return KnowledgeGraph(db)


def test_text_extraction_with_units() -> None:
    ex = KnowledgeExtractor(Ontology())
    claims = ex.extract_text("Water boils at 100 °C at sea level. Copper is a metal. Iron melts at 1538 °C.")
    triples = {(c.subject, c.relation, c.object) for c in claims}
    assert any(r == "boiling_point" and s.lower() == "water" for s, r, _ in triples)
    assert any(r == "is_a" and s.lower() == "copper" for s, r, _ in triples)
    melt = next(c for c in claims if c.relation == "melting_point")
    assert melt.unit in {"°C", "degC"} and abs(melt.value_num - 1538) < 1e-9


def test_table_extraction_maps_columns_through_ontology() -> None:
    ex = KnowledgeExtractor(Ontology())
    table = pa.table({"material": ["Copper", "Aluminium", "Iron"], "density_g_cm3": [8.96, 2.70, 7.87],
                      "melting_point_k": [1357.8, 933.5, 1811.0]})
    claims = ex.extract_table(table, detect_schema(table), dataset_id="d1")
    rels = {c.relation for c in claims}
    assert {"density", "melting_point"} <= rels
    dens = next(c for c in claims if c.relation == "density" and c.subject == "Copper")
    assert dens.unit in {"g/cm³", "g/cm3"}


def test_entity_resolution_merges_spelling_variants_only() -> None:
    assert spelling_key("Aluminium") == spelling_key("Aluminum")
    assert similarity("aluminium", "aluminum") >= 0.95
    assert similarity("iron", "iridium") < 0.9
    result = EntityResolver(0.9).resolve(["Aluminum", "Sulphur", "Iron"], known=["Aluminium", "Sulfur", "Iridium"])
    assert result.canonical["Aluminum"] == "Aluminium" and result.canonical["Sulphur"] == "Sulfur"
    assert result.canonical["Iron"] == "Iron" and len(result.merges) == 2


def test_statistics_control_false_discoveries() -> None:
    rng = np.random.default_rng(0)
    x = rng.normal(size=300)
    m = np.column_stack([x, 2 * x + rng.normal(scale=0.1, size=300)] + [rng.normal(size=300) for _ in range(10)])
    names = ["a", "b"] + [f"noise{i}" for i in range(10)]
    rels = correlations(m, names, alpha=0.01, min_abs=0.3)
    pairs = {frozenset((r.a, r.b)) for r in rels}
    assert frozenset(("a", "b")) in pairs and len(pairs) <= 2
    q = benjamini_hochberg([0.001, 0.01, 0.02, 0.8])
    assert q[0] <= q[1] <= q[2] <= q[3] and q[3] <= 1.0


def test_granger_detects_lagged_cause() -> None:
    rng = np.random.default_rng(1)
    cause = rng.normal(size=500)
    effect = np.roll(cause, 2) * 0.9 + rng.normal(scale=0.2, size=500)
    res = granger_test(cause, effect, max_lag=4)
    assert res is not None and res["p_value"] < 1e-6 and res["lag"] == 2
    assert granger_test(effect, rng.normal(size=500), max_lag=4)["p_value"] > 0.001


def test_contradictions_are_kept_not_overwritten(tmp_path: Any) -> None:
    kg = _kg(tmp_path)
    lead, _ = kg.upsert_node("Lead", "entity")
    kg.add_claim(lead, "melting_point", "327.5 °C", 327.5, "°C", dataset_id="d1")
    kg.add_claim(lead, "melting_point", "600.6 K", 600.6, "K", dataset_id="d2")  # same value, other unit
    kg.add_claim(lead, "melting_point", "650 °F", 650.0, "°F", dataset_id="d3")  # disagrees (~616 K)
    node = kg.node(lead)
    statuses = sorted(c["status"] for c in node["claims"])
    assert Status.CONTESTED in statuses and len(node["claims"]) >= 2
    assert all(c["status"] not in Status.TRAINABLE for c in node["claims"] if c["status"] == Status.CONTESTED)


def test_synthesis_stage_separates_knowledge_kinds(synthesised: dict[str, Any]) -> None:
    rt = synthesised["rt"]
    stats = rt.kg.stats()
    edge_status = stats["edge_status"]
    assert edge_status.get(Status.SOURCE_ASSERTED, 0) + edge_status.get(Status.CORROBORATED, 0) > 20
    assert edge_status.get(Status.STATISTICAL, 0) >= 1
    assert edge_status.get(Status.HYPOTHESIS, 0) >= 1
    # hypotheses and associations are never offered as trainable facts
    facts = rt.kg.facts(statuses=Status.TRAINABLE)
    assert facts and all(f["status"] in Status.TRAINABLE for f in facts)
    assert not any(f["relation"] in {"may_cause", "statistically_associated_with"} for f in facts)
    water = rt.kg.find("water")
    assert water is not None and any(c["attribute"] == "boiling_point" for c in water["claims"])
