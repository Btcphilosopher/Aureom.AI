"""Semantic memory: what the engine knows, retrievable by similarity, entity, date, source and subject.

Three kinds of entries are embedded into vector memory, each with a payload that traces it to its origin:

* ``record``  – a source record (dataset, version, record id, split, date, subject domain, entities mentioned);
* ``concept`` – a semantic-compression concept (its canonical text, member records, exceptions);
* ``fact``    – a knowledge-graph claim or relationship, with its verification status.

Retrieval never loses provenance: every hit carries the ids needed to reach the stored record, the dataset version
it came from and the immutable raw archive (``trace``).
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

import numpy as np
from sqlalchemy import select

from ..common.hashing import sha256_text
from ..common.ids import utcnow
from ..common.logging import get_logger
from ..common.text import normalise_name
from ..infrastructure.database import (
    Database,
    DatasetRow,
    DatasetVersionRow,
    MemoryItemRow,
    RecordRow,
)
from ..infrastructure.object_store import ObjectStore
from .knowledge_graph import KnowledgeGraph, Status
from .vector_memory import VectorHit, VectorMemory

log = get_logger("memory.semantic")


def fact_text(fact: dict[str, Any]) -> str:
    return f"{fact['subject']} {fact['relation'].replace('_', ' ')} {fact['object']}"


class SemanticMemory:
    def __init__(self, db: Database, store: ObjectStore, kg: KnowledgeGraph, vectors: VectorMemory,
                 embedder: Any, batch_size: int = 512) -> None:
        self.db = db
        self.store = store
        self.kg = kg
        self.vectors = vectors
        self.embedder = embedder
        self.batch_size = batch_size

    # ------------------------------------------------------------------------------------------- indexing
    def _add(self, ids: list[str], texts: list[str], payloads: list[dict[str, Any]]) -> int:
        written = 0
        for start in range(0, len(ids), self.batch_size):
            chunk = slice(start, start + self.batch_size)
            vecs = self.embedder.encode(texts[chunk])
            written += self.vectors.add(ids[chunk], np.asarray(vecs), payloads[chunk])
        return written

    def index_version(self, version: Any, entities_by_record: dict[str, list[str]] | None = None,
                      max_records: int = 50000) -> int:
        """Embed the new records of a dataset version."""
        from ..ingestion.pipeline import record_texts

        table = version.new_rows()
        if table.num_rows == 0:
            return 0
        rows = record_texts(version, table.slice(0, max_records))
        ts_col = version.schema.timestamp_column
        dates = table.column(ts_col).to_pylist()[:max_records] if ts_col and ts_col in table.column_names else None
        created = version.metadata.get("ingested_at") or utcnow().isoformat()
        ids, texts, payloads = [], [], []
        for i, (rid, split, text) in enumerate(rows):
            if not text.strip():
                continue
            date = dates[i] if dates else None
            date = date.isoformat() if isinstance(date, datetime) else (str(date) if date else created)
            ids.append("rec:" + rid)
            texts.append(text)
            payloads.append({"kind": "record", "record_id": rid, "dataset_id": version.dataset_id,
                             "version_id": version.version_id, "dataset": version.name, "split": split,
                             "subject": version.domain, "date": date[:32], "uri": version.uri,
                             "entities": (entities_by_record or {}).get(rid, [])[:12], "text": text[:300]})
        written = self._add(ids, texts, payloads)
        with self.db.session() as s:
            item_id = "mem_v_" + version.version_id
            if s.get(MemoryItemRow, item_id) is None:
                s.add(MemoryItemRow(id=item_id, tier="semantic", kind="record_index", ref_key=version.table_key,
                                    subject=version.domain, dataset_id=version.dataset_id,
                                    source_refs_json=[{"dataset_id": version.dataset_id,
                                                       "version_id": version.version_id, "uri": version.uri}],
                                    item_date=utcnow(), details_json={"records": written, "dataset": version.name}))
        return written

    def index_concepts(self, concepts: list[dict[str, Any]]) -> int:
        ids, texts, payloads = [], [], []
        rows = []
        for c in concepts:
            ids.append("con:" + c["concept_id"])
            texts.append(c["canonical_text"])
            payloads.append({"kind": "concept", "concept_id": c["concept_id"], "label": c["label"],
                             "dataset_id": c.get("dataset_id"), "record_id": c["canonical_record_id"],
                             "members": c.get("member_ids", [])[:50], "size": c.get("size", 1),
                             "exceptions": c.get("exceptions", [])[:10], "subject": c.get("subject", ""),
                             "text": c["canonical_text"][:300]})
            rows.append(MemoryItemRow(id="mem_c_" + c["concept_id"], tier="semantic", kind="concept",
                                      ref_key="con:" + c["concept_id"], subject=c["label"][:200],
                                      entities_json=c.get("keywords", [])[:10], dataset_id=c.get("dataset_id"),
                                      source_refs_json=[{"record_id": c["canonical_record_id"],
                                                         "members": len(c.get("member_ids", []))}],
                                      item_date=utcnow(), importance=float(c.get("size", 1)),
                                      details_json={"keywords": c.get("keywords", [])[:10]}))
        written = self._add(ids, texts, payloads)
        with self.db.session() as s:
            for row in rows:
                if s.get(MemoryItemRow, row.id) is None:
                    s.add(row)
        return written

    def index_facts(self, statuses: set[str] | None = None) -> int:
        """(Re-)embed knowledge-graph facts. Status is part of the payload, so retrieval for training can be
        restricted to established facts while analysts can still search hypotheses."""
        statuses = statuses or (Status.TRAINABLE | {Status.STATISTICAL, Status.HYPOTHESIS, Status.CONTESTED})
        facts = self.kg.facts(statuses=statuses)
        ids = ["fact:" + f["id"] for f in facts]
        texts = [fact_text(f) for f in facts]
        payloads = [{"kind": "fact", "fact_id": f["id"], "status": f["status"], "subject": normalise_name(f["subject"]),
                     "relation": f["relation"], "object": f["object"], "datasets": f["datasets"],
                     "entities": [normalise_name(f["subject"])], "text": fact_text(f)[:300]} for f in facts]
        stale = [i for i in self.vectors.all_ids() if i.startswith("fact:") and i not in set(ids)]
        if stale:
            self.vectors.remove(stale)
        return self._add(ids, texts, payloads)

    # ------------------------------------------------------------------------------------------- retrieval
    def search(self, query: str, k: int = 10, where: dict[str, Any] | None = None) -> list[VectorHit]:
        vec = self.embedder.encode([query])[0]
        hits = self.vectors.search(np.asarray(vec), k, where)
        if hits:
            self._touch([h.id for h in hits])
        return hits

    def retrieve(self, query: str | None = None, k: int = 10, *, entity: str | None = None,
                 date_from: str | None = None, date_to: str | None = None, source: str | None = None,
                 subject: str | None = None, kind: str | None = None, trainable_only: bool = False) -> dict[str, Any]:
        """Unified retrieval. ``query`` ranks by similarity; the other arguments filter (entity, date range,
        source dataset, subject domain, entry kind). Without a query, filters select entries directly."""
        where: dict[str, Any] = {}
        if kind:
            where["kind"] = kind
        if source:
            where["dataset_id"] = source
        if subject:
            where["subject"] = subject
        if entity:
            where["entities"] = normalise_name(entity)
        if date_from or date_to:
            where["date"] = {**({"gte": date_from} if date_from else {}), **({"lte": date_to} if date_to else {})}
        if trainable_only:
            where["status"] = list(Status.TRAINABLE)
        if query:
            hits = [h.to_dict() for h in self.search(query, k, where or None)]
        else:
            hits = self._scan(where, k)
        out: dict[str, Any] = {"query": query, "filters": where, "hits": hits}
        if entity:
            out["entity"] = self.kg.find(entity)
        return out

    def _scan(self, where: dict[str, Any], k: int) -> list[dict[str, Any]]:
        from .vector_memory import matches

        out = []
        ids = self.vectors.all_ids()
        for start in range(0, len(ids), 2048):
            for vid, _vec, payload in self.vectors.get(ids[start:start + 2048]):
                if matches(payload, where):
                    out.append({"id": vid, "score": None, "payload": payload})
                    if len(out) >= k:
                        return out
        return out

    def by_entity(self, name: str, k: int = 20) -> dict[str, Any]:
        node = self.kg.find(name)
        hits = self.retrieve(name, k, entity=name)["hits"]
        if len(hits) < k:
            seen = {h["id"] for h in hits}
            hits += [h for h in self.retrieve(name, k)["hits"] if h["id"] not in seen][: k - len(hits)]
        return {"entity": node, "related": hits}

    def by_date(self, date_from: str, date_to: str, k: int = 50) -> list[dict[str, Any]]:
        return self.retrieve(None, k, date_from=date_from, date_to=date_to)["hits"]

    def by_source(self, dataset_id: str, k: int = 50) -> list[dict[str, Any]]:
        return self.retrieve(None, k, source=dataset_id)["hits"]

    def by_subject(self, subject: str, query: str | None = None, k: int = 50) -> list[dict[str, Any]]:
        return self.retrieve(query, k, subject=subject)["hits"]

    def trace(self, memory_id: str) -> dict[str, Any]:
        """Follow a memory entry back to its record, dataset version, source file and raw archive manifest."""
        got = self.vectors.get([memory_id])
        if not got:
            return {"id": memory_id, "found": False}
        _, _, payload = got[0]
        out: dict[str, Any] = {"id": memory_id, "found": True, "payload": payload}
        record_id = payload.get("record_id")
        with self.db.session() as s:
            if record_id:
                rec = s.get(RecordRow, record_id)
                if rec is not None:
                    out["record"] = {"id": rec.id, "dataset_id": rec.dataset_id, "split": rec.split,
                                     "origin": rec.origin, "first_version_id": rec.first_version_id,
                                     "last_version_id": rec.last_version_id, "removed": rec.removed}
            version_id = payload.get("version_id") or (out.get("record") or {}).get("first_version_id")
            if version_id:
                v = s.get(DatasetVersionRow, version_id)
                if v is not None:
                    d = s.get(DatasetRow, v.dataset_id)
                    out["version"] = {"id": v.id, "number": v.number, "sha256": v.content_sha256,
                                      "archive_manifest_key": v.archive_manifest_key, "table_key": v.table_key,
                                      "provenance": v.provenance_json}
                    out["dataset"] = {"id": d.id, "name": d.name, "uri": d.uri, "domain": d.domain} if d else None
        if payload.get("kind") == "fact":
            out["evidence"] = (self.kg.evidence_for(edge_id=payload["fact_id"]) if payload["fact_id"].startswith("e_")
                               else self.kg.evidence_for(claim_id=payload["fact_id"]))[:20]
        return out

    def _touch(self, ids: list[str]) -> None:
        """Access statistics feed the consolidation policy (frequently used memories stay in fast tiers)."""
        keys = [sha256_text(i)[:24] for i in ids]
        with self.db.session() as s:
            now = utcnow()
            for key, vid in zip(keys, ids):
                row = s.get(MemoryItemRow, "mem_a_" + key)
                if row is None:
                    s.add(MemoryItemRow(id="mem_a_" + key, tier="semantic", kind="access", ref_key=vid,
                                        access_count=1, last_access=now))
                else:
                    row.access_count += 1
                    row.last_access = now

    # ------------------------------------------------------------------------------------------- evaluation
    def retrieval_accuracy(self, probes: list[tuple[str, str]], k: int = 5) -> dict[str, float]:
        """Fraction of probes (query text, expected memory id) whose expected entry is in the top-k, and the mean
        reciprocal rank. Probes come from held-out paraphrases, never from the indexed text itself."""
        if not probes:
            return {"recall_at_k": float("nan"), "mrr": float("nan"), "n": 0}
        hits, rr = 0, 0.0
        vecs = self.embedder.encode([q for q, _ in probes])
        for (query, expected), vec in zip(probes, vecs):
            ranked = [h.id for h in self.vectors.search(np.asarray(vec), k)]
            if expected in ranked:
                hits += 1
                rr += 1.0 / (ranked.index(expected) + 1)
        return {"recall_at_k": hits / len(probes), "mrr": rr / len(probes), "n": len(probes), "k": k}

    def save(self) -> None:
        self.vectors.save()

    def stats(self) -> dict[str, Any]:
        kinds: dict[str, int] = {}
        ids = self.vectors.all_ids()
        for i in ids:
            prefix = i.split(":", 1)[0]
            kinds[prefix] = kinds.get(prefix, 0) + 1
        return {**self.vectors.stats(), "by_kind": kinds}


def memory_items(db: Database, tier: str | None = None, limit: int = 200) -> list[dict[str, Any]]:
    with db.session() as s:
        q = select(MemoryItemRow).where(MemoryItemRow.kind != "access")
        if tier:
            q = q.where(MemoryItemRow.tier == tier)
        rows = s.execute(q.order_by(MemoryItemRow.importance.desc()).limit(limit)).scalars()
        return [{"id": r.id, "tier": r.tier, "kind": r.kind, "ref_key": r.ref_key, "subject": r.subject,
                 "dataset_id": r.dataset_id, "importance": r.importance, "access_count": r.access_count,
                 "details": r.details_json} for r in rows]
