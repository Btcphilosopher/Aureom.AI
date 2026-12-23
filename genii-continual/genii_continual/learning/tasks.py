"""Learning tasks and the evaluation vault.

A *task* is one unit of new knowledge arriving in a cycle:

* a **record task** – the new records of a dataset version, learned self-supervised (language modelling of the
  record text). Held-out records of the version form its evaluation set (generalisation).
* a **fact task** – knowledge-graph facts that became trainable (source-asserted, corroborated or verified) in a
  cycle, learned as ``subject | relation | object`` completions. Each fact also gets a multiple-choice probe
  (true object against objects of the same relation), so retention is measured as accuracy, not only loss.

The evaluation vault guarantees isolation: a record whose content hash falls in the held-out split is never part
of a training batch, synthetic examples never enter evaluation sets, and every training batch is checked against
the vault before the optimiser sees it (``EvaluationVault.check`` raises ``LeakageError``).

Task example sets are written to the object store when first built, so any training run can be reproduced from
exactly the examples it used.
"""

from __future__ import annotations

import json
import random
from dataclasses import asdict, dataclass, field
from typing import Any

from sqlalchemy import select

from ..common.hashing import is_holdout, record_hash, sha256_text, stable_seed
from ..common.ids import utcnow
from ..common.logging import get_logger
from ..infrastructure.database import Database, RecordRow, TaskRow
from ..infrastructure.object_store import ObjectStore
from ..memory.knowledge_graph import KnowledgeGraph, Status

log = get_logger("learning.tasks")


class LeakageError(RuntimeError):
    """An evaluation example reached a training batch."""


@dataclass
class Example:
    prompt: str
    completion: str
    task_id: str
    kind: str = "record"  # record | fact | synthetic
    record_id: str | None = None
    origin: str = "original"  # original | synthetic
    weight: float = 1.0
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def key(self) -> str:
        return sha256_text(f"{self.prompt}\x1f{self.completion}")[:24]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Example:
        return cls(**data)


@dataclass
class Task:
    id: str
    kind: str  # records | facts
    domain: str
    dataset_id: str | None
    cycle_id: str | None
    train: list[Example] = field(default_factory=list)
    holdout: list[Example] = field(default_factory=list)
    probes: list[dict[str, Any]] = field(default_factory=list)  # multiple choice: prompt, answer, options

    def key(self) -> str:
        return f"learning/tasks/{self.id}.json"

    def save(self, store: ObjectStore) -> str:
        payload = {"id": self.id, "kind": self.kind, "domain": self.domain, "dataset_id": self.dataset_id,
                   "cycle_id": self.cycle_id, "train": [e.to_dict() for e in self.train],
                   "holdout": [e.to_dict() for e in self.holdout], "probes": self.probes}
        return store.put(self.key(), json.dumps(payload, ensure_ascii=False).encode("utf-8"))

    @classmethod
    def load(cls, store: ObjectStore, task_id: str) -> Task:
        data = json.loads(store.get(f"learning/tasks/{task_id}.json"))
        return cls(id=data["id"], kind=data["kind"], domain=data["domain"], dataset_id=data["dataset_id"],
                   cycle_id=data["cycle_id"], train=[Example.from_dict(e) for e in data["train"]],
                   holdout=[Example.from_dict(e) for e in data["holdout"]], probes=data.get("probes", []))

    def summary(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "domain": self.domain, "dataset_id": self.dataset_id,
                "cycle_id": self.cycle_id, "train": len(self.train), "holdout": len(self.holdout),
                "probes": len(self.probes)}


def fact_prompt(subject: str, relation: str) -> str:
    return f"{subject} | {relation.replace('_', ' ')} |"


class EvaluationVault:
    """Knows every held-out record and fact and refuses training batches that contain one."""

    def __init__(self, db: Database, holdout_fraction: float) -> None:
        self.db = db
        self.fraction = holdout_fraction
        self._holdout_records: set[str] | None = None
        self.extra_keys: set[str] = set()

    def holdout_records(self) -> set[str]:
        if self._holdout_records is None:
            with self.db.session() as s:
                self._holdout_records = {r for (r,) in s.execute(select(RecordRow.id).where(RecordRow.split == "holdout"))}
        return self._holdout_records

    def refresh(self) -> None:
        self._holdout_records = None

    def is_holdout_fact(self, fact_id: str) -> bool:
        return is_holdout(fact_id, self.fraction)

    def register(self, examples: list[Example]) -> None:
        self.extra_keys.update(e.key for e in examples)

    def check(self, examples: list[Example]) -> None:
        holdout = self.holdout_records()
        for e in examples:
            if e.record_id and e.record_id in holdout:
                raise LeakageError(f"held-out record {e.record_id} in a training batch (task {e.task_id})")
            if e.meta.get("fact_id") and self.is_holdout_fact(e.meta["fact_id"]):
                raise LeakageError(f"held-out fact {e.meta['fact_id']} in a training batch")
            if e.key in self.extra_keys:
                raise LeakageError(f"evaluation example text in a training batch (task {e.task_id})")


class TaskBuilder:
    def __init__(self, db: Database, store: ObjectStore, kg: KnowledgeGraph, vault: EvaluationVault,
                 min_records: int = 8, max_records: int = 4000, options: int = 4, seed: int = 0) -> None:
        self.db = db
        self.store = store
        self.kg = kg
        self.vault = vault
        self.min_records = min_records
        self.max_records = max_records
        self.options = options
        self.seed = seed
        self._train_keys: set[str] | None = None

    def _known(self) -> tuple[set[str], set[str]]:
        """Text keys of every training and evaluation example of the tasks built so far."""
        if self._train_keys is None:
            self._train_keys = set()
            for task in self.load_all():
                self._train_keys.update(e.key for e in task.train)
                self.vault.register(task.holdout)
        return self._train_keys, self.vault.extra_keys

    def _separate(self, train: list[Example], holdout: list[Example]) -> tuple[list[Example], list[Example]]:
        """Split by text, not only by record: records with identical text but different hidden fields can land in
        different splits, and text is what the model sees. Evaluation examples whose text was already trained on
        are dropped (they would measure memory, not generalisation); training examples whose text is an
        evaluation example are dropped (they would leak)."""
        trained, evaluated = self._known()
        holdout = [e for e in holdout if e.key not in trained]
        held = evaluated | {e.key for e in holdout}
        train = [e for e in train if e.key not in held]
        return train, holdout

    def _register(self, task: Task) -> Task:
        self.vault.register(task.holdout)
        if self._train_keys is not None:
            self._train_keys.update(e.key for e in task.train)
        task.save(self.store)
        with self.db.session() as s:
            row = s.get(TaskRow, task.id)
            if row is None:
                s.add(TaskRow(id=task.id, dataset_id=task.dataset_id, domain=task.domain, kind=task.kind,
                              created_cycle_id=task.cycle_id, n_train=len(task.train), n_holdout=len(task.holdout)))
        return task

    def build_record_task(self, version: Any, cycle_id: str | None) -> Task | None:
        from ..ingestion.pipeline import record_texts

        if version.n_new_records < self.min_records or version.modality in {"vector", "image", "audio", "video"}:
            return None
        task_id = "t_" + version.version_id
        if self.store.exists(f"learning/tasks/{task_id}.json"):
            return Task.load(self.store, task_id)
        rows = record_texts(version)
        rng = random.Random(stable_seed(self.seed, task_id))
        rng.shuffle(rows)
        train, holdout = [], []
        for rid, split, text in rows[: self.max_records]:
            if not text.strip():
                continue
            ex = Example("", text, task_id, "record", rid, meta={"dataset_id": version.dataset_id,
                                                                 "version_id": version.version_id})
            (holdout if split == "holdout" else train).append(ex)
        train, holdout = self._separate(train, holdout)
        if len(train) < self.min_records // 2 or not holdout:
            return None
        task = Task(task_id, "records", version.domain or "general", version.dataset_id, cycle_id, train, holdout)
        return self._register(task)

    def _seen_facts(self) -> set[str]:
        return set(self.db.get_control("learning.facts_seen", {"ids": []}).get("ids", []))

    def build_fact_task(self, cycle_id: str | None, domain: str = "knowledge") -> Task | None:
        """Facts that became trainable since the last fact task."""
        task_id = f"f_{cycle_id}"
        if self.store.exists(f"learning/tasks/{task_id}.json"):
            return Task.load(self.store, task_id)
        facts = [f for f in self.kg.facts(statuses=Status.TRAINABLE) if f["relation"] not in {"describes"}]
        seen = self._seen_facts()
        new = [f for f in facts if f["id"] not in seen]
        if len(new) < 4:
            return None
        by_relation: dict[str, list[str]] = {}
        for f in facts:
            by_relation.setdefault(f["relation"], [])
            if f["object"] not in by_relation[f["relation"]]:
                by_relation[f["relation"]].append(f["object"])
        train, holdout, probes = [], [], []
        for f in new:
            prompt, completion = fact_prompt(f["subject"], f["relation"]), " " + f["object"]
            ex = Example(prompt, completion, task_id, "fact", meta={"fact_id": f["id"], "status": f["status"]})
            is_eval = self.vault.is_holdout_fact(f["id"])
            (holdout if is_eval else train).append(ex)
            pool = [o for o in by_relation[f["relation"]] if o != f["object"]]
            if pool:
                rng = random.Random(stable_seed(self.seed, f["id"]))
                options = [f["object"], *rng.sample(pool, min(self.options - 1, len(pool)))]
                rng.shuffle(options)
                probes.append({"prompt": prompt, "answer": " " + f["object"], "options": [" " + o for o in options],
                               "fact_id": f["id"], "split": "holdout" if is_eval else "train"})
        train, holdout = self._separate(train, holdout)
        if not train:
            return None
        task = Task(task_id, "facts", domain, None, cycle_id, train, holdout, probes)
        self.db.set_control("learning.facts_seen", {"ids": sorted(seen | {f["id"] for f in new}),
                                                    "updated_at": utcnow().isoformat()})
        return self._register(task)

    def tasks(self) -> list[TaskRow]:
        with self.db.session() as s:
            return list(s.execute(select(TaskRow).order_by(TaskRow.created_at, TaskRow.id)).scalars())

    def load(self, task_id: str) -> Task:
        return Task.load(self.store, task_id)

    def load_all(self) -> list[Task]:
        out = []
        for row in self.tasks():
            try:
                out.append(self.load(row.id))
            except FileNotFoundError:
                log.warning("task %s has no stored examples", row.id)
        return out


def synthetic_examples(rows: list[dict[str, Any]], task_id: str) -> list[Example]:
    """Approved synthetic rows as training examples, labelled synthetic so they never count as evidence or
    evaluation data."""
    out = []
    for r in rows:
        out.append(Example(r.get("prompt", ""), r["completion"], task_id, "synthetic", None, "synthetic",
                           weight=float(r.get("weight", 0.5)), meta={"generator": r.get("generator"),
                                                                     "batch_id": r.get("batch_id"),
                                                                     "source_dataset_id": r.get("source_dataset_id"),
                                                                     "hash": record_hash(r)}))
    return out
