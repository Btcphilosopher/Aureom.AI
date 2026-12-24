"""Knowledge compression: raw dataset -> extracted concepts -> relationships -> knowledge graph -> compact
representation.

The structured form (triples) is measured against the raw bytes it came from, together with how much of the
source it covers. The compact form is a DistMult knowledge-graph embedding (Yang et al., 2015); its fidelity is
the share of stored triples it ranks first among all candidate objects (filtered Hits@1), with Hits@10 and MRR.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np
import torch
import torch.nn.functional as F

from ..common.text import normalise_name
from .lossless_compression import compress_bytes


@dataclass
class KnowledgeCompressionResult:
    raw_bytes: int
    triples: int
    entities: int
    relations: int
    triple_bytes: int
    embedding_bytes: int
    sentence_coverage: float
    hits_at_1: float | None = None
    hits_at_10: float | None = None
    mrr: float | None = None
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def structural_ratio(self) -> float:
        return self.raw_bytes / max(1, self.triple_bytes)


class DistMult(torch.nn.Module):
    def __init__(self, n_entities: int, n_relations: int, dim: int) -> None:
        super().__init__()
        self.ent = torch.nn.Embedding(n_entities, dim)
        self.rel = torch.nn.Embedding(n_relations, dim)
        torch.nn.init.xavier_uniform_(self.ent.weight)
        torch.nn.init.xavier_uniform_(self.rel.weight)

    def score_all(self, h: torch.Tensor, r: torch.Tensor) -> torch.Tensor:
        return (self.ent(h) * self.rel(r)) @ self.ent.weight.T


def train_kg_embedding(triples: list[tuple[int, int, int]], n_entities: int, n_relations: int, dim: int = 32,
                       epochs: int = 150, lr: float = 0.02, seed: int = 0) -> tuple[DistMult, list[float]]:
    """1-N training: every (head, relation) is scored against all entities with binary cross-entropy."""
    torch.manual_seed(seed)
    model = DistMult(n_entities, n_relations, dim)
    optimiser = torch.optim.Adam(model.parameters(), lr=lr)
    hr: dict[tuple[int, int], list[int]] = {}
    for h, r, t in triples:
        hr.setdefault((h, r), []).append(t)
    keys = list(hr)
    heads = torch.tensor([k[0] for k in keys])
    rels = torch.tensor([k[1] for k in keys])
    targets = torch.zeros(len(keys), n_entities)
    for i, k in enumerate(keys):
        targets[i, hr[k]] = 1.0
    losses = []
    for _ in range(epochs):
        logits = model.score_all(heads, rels)
        loss = F.binary_cross_entropy_with_logits(logits, targets * 0.95 + 0.025 / max(1, n_entities))
        loss = loss + 1e-4 * (model.ent.weight.pow(2).mean() + model.rel.weight.pow(2).mean())
        optimiser.zero_grad()
        loss.backward()
        optimiser.step()
        losses.append(float(loss.detach()))
    return model, losses


def ranking_metrics(model: DistMult, triples: list[tuple[int, int, int]]) -> dict[str, float]:
    hr: dict[tuple[int, int], set[int]] = {}
    for h, r, t in triples:
        hr.setdefault((h, r), set()).add(t)
    ranks = []
    with torch.no_grad():
        for h, r, t in triples:
            scores = model.score_all(torch.tensor([h]), torch.tensor([r]))[0]
            others = [o for o in hr[(h, r)] if o != t]
            if others:
                scores[others] = -float("inf")
            ranks.append(int((scores > scores[t]).sum()) + 1)
    ranks_arr = np.asarray(ranks)
    return {"hits_at_1": float(np.mean(ranks_arr <= 1)), "hits_at_10": float(np.mean(ranks_arr <= 10)),
            "mrr": float(np.mean(1.0 / ranks_arr))}


def compress_knowledge(claims: list[Any], raw_text_bytes: int, sentences_total: int, dim: int = 32,
                       epochs: int = 150, seed: int = 0) -> KnowledgeCompressionResult:
    entity_index: dict[str, int] = {}
    relation_index: dict[str, int] = {}
    triples: list[tuple[int, int, int]] = []
    lines = []
    covered_sentences = set()
    for c in claims:
        if not c.polarity:
            continue
        h = entity_index.setdefault(normalise_name(c.subject), len(entity_index))
        obj = normalise_name(c.object) if c.object_kind == "entity" else c.object.strip().lower()
        t = entity_index.setdefault(obj, len(entity_index))
        r = relation_index.setdefault(c.relation, len(relation_index))
        triples.append((h, r, t))
        lines.append(f"{c.subject}\t{c.relation}\t{c.object}")
        covered_sentences.add(c.statement)
    triples = list(dict.fromkeys(triples))
    triple_bytes = len(compress_bytes("\n".join(lines).encode(), "zstd", 19)) if lines else 0
    result = KnowledgeCompressionResult(
        raw_bytes=raw_text_bytes, triples=len(triples), entities=len(entity_index), relations=len(relation_index),
        triple_bytes=triple_bytes, embedding_bytes=(len(entity_index) + len(relation_index)) * dim * 4,
        sentence_coverage=len(covered_sentences) / max(1, sentences_total))
    if len(triples) >= 5 and len(entity_index) >= 3:
        model, losses = train_kg_embedding(triples, len(entity_index), len(relation_index), dim, epochs, seed=seed)
        metrics = ranking_metrics(model, triples)
        result.hits_at_1, result.hits_at_10, result.mrr = metrics["hits_at_1"], metrics["hits_at_10"], metrics["mrr"]
        result.details["final_loss"] = losses[-1]
    return result
