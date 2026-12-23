"""Vector memory: similarity search over embedded records, concepts and facts.

Backends share one interface so the rest of the engine never depends on where vectors live:

* ``NumpyVectorMemory`` – exact cosine search; vectors and payloads persisted as HDF5 in the object store.
* ``IVFPQVectorMemory`` – inverted-file index with product quantisation (coarse k-means cells, PQ-coded residuals,
  exact re-ranking of the shortlist). Memory per vector is ``subspaces`` bytes instead of ``4·dim``.
* ``FaissVectorMemory`` – FAISS flat or IVF-PQ index (``pip install faiss-cpu``).
* ``QdrantVectorMemory`` – a Qdrant server over its REST API, with payload filters evaluated server side.

Every entry carries a payload (dataset, version, record, subject, date, kind ...) so every hit is traceable to
its origin, and searches can be filtered on those fields.
"""

from __future__ import annotations

import io
import json
import threading
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..common.logging import get_logger
from ..infrastructure.object_store import ObjectStore

log = get_logger("memory.vectors")


@dataclass
class VectorHit:
    id: str
    score: float
    payload: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "score": round(float(self.score), 6), "payload": self.payload}


def _normalise(x: np.ndarray) -> np.ndarray:
    x = np.asarray(x, dtype=np.float32)
    if x.ndim == 1:
        x = x[None, :]
    norms = np.linalg.norm(x, axis=1, keepdims=True)
    return x / np.maximum(norms, 1e-12)


def matches(payload: dict[str, Any], where: dict[str, Any] | None) -> bool:
    """Payload filter. Values may be a scalar (equality), a list/set (membership) or a dict with any of
    ``gte``/``lte``/``gt``/``lt`` (ranges; ISO dates compare as text)."""
    if not where:
        return True
    for key, cond in where.items():
        value = payload.get(key)
        if isinstance(cond, dict):
            if value is None:
                return False
            if "gte" in cond and not value >= cond["gte"]:
                return False
            if "lte" in cond and not value <= cond["lte"]:
                return False
            if "gt" in cond and not value > cond["gt"]:
                return False
            if "lt" in cond and not value < cond["lt"]:
                return False
        elif isinstance(cond, (list, tuple, set, frozenset)):
            if isinstance(value, list):
                if not set(value) & set(cond):
                    return False
            elif value not in cond:
                return False
        elif isinstance(value, list):
            if cond not in value:
                return False
        elif value != cond:
            return False
    return True


class VectorMemory(ABC):
    name = "abstract"

    def __init__(self, dim: int, store: ObjectStore | None = None, collection: str = "memory") -> None:
        self.dim = dim
        self.store = store
        self.collection = collection
        self._lock = threading.RLock()

    @abstractmethod
    def add(self, ids: list[str], vectors: np.ndarray, payloads: list[dict[str, Any]]) -> int:
        """Insert or replace entries; returns the number written."""

    @abstractmethod
    def search(self, query: np.ndarray, k: int = 10, where: dict[str, Any] | None = None) -> list[VectorHit]: ...

    @abstractmethod
    def remove(self, ids: list[str]) -> int: ...

    @abstractmethod
    def count(self) -> int: ...

    @abstractmethod
    def get(self, ids: list[str]) -> list[tuple[str, np.ndarray, dict[str, Any]]]: ...

    def all_ids(self) -> list[str]:
        return []

    def save(self) -> None:  # noqa: B027 - optional for server-backed memories
        pass

    def stats(self) -> dict[str, Any]:
        return {"backend": self.name, "count": self.count(), "dim": self.dim}


# ------------------------------------------------------------------------------------------------ exact (numpy)

class NumpyVectorMemory(VectorMemory):
    """Exact cosine search. Persisted to ``memory/vectors/<collection>.h5``."""

    name = "numpy"

    def __init__(self, dim: int, store: ObjectStore | None = None, collection: str = "memory") -> None:
        super().__init__(dim, store, collection)
        self.ids: list[str] = []
        self.index: dict[str, int] = {}
        self.vectors = np.zeros((0, dim), dtype=np.float32)
        self.payloads: list[dict[str, Any]] = []
        self._dirty = False
        self.load()

    @property
    def key(self) -> str:
        return f"memory/vectors/{self.collection}.h5"

    def add(self, ids: list[str], vectors: np.ndarray, payloads: list[dict[str, Any]]) -> int:
        if not ids:
            return 0
        vecs = _normalise(vectors)
        if vecs.shape[1] != self.dim:
            raise ValueError(f"vector dimension {vecs.shape[1]} != memory dimension {self.dim}")
        with self._lock:
            new_rows = []
            for i, (vid, payload) in enumerate(zip(ids, payloads)):
                if vid in self.index:
                    j = self.index[vid]
                    self.vectors[j] = vecs[i]
                    self.payloads[j] = payload
                else:
                    self.index[vid] = len(self.ids) + len(new_rows)
                    new_rows.append(i)
                    self.payloads.append(payload)
            if new_rows:
                self.ids.extend(ids[i] for i in new_rows)
                self.vectors = np.vstack([self.vectors, vecs[new_rows]])
            self._dirty = True
        return len(ids)

    def _candidates(self, where: dict[str, Any] | None) -> np.ndarray:
        if not where:
            return np.arange(len(self.ids))
        return np.array([i for i, p in enumerate(self.payloads) if matches(p, where)], dtype=np.int64)

    def search(self, query: np.ndarray, k: int = 10, where: dict[str, Any] | None = None) -> list[VectorHit]:
        with self._lock:
            if not self.ids:
                return []
            q = _normalise(query)[0]
            cand = self._candidates(where)
            if len(cand) == 0:
                return []
            scores = self.vectors[cand] @ q
            top = np.argsort(-scores)[:k]
            return [VectorHit(self.ids[cand[i]], float(scores[i]), self.payloads[cand[i]]) for i in top]

    def search_many(self, queries: np.ndarray, k: int = 10) -> tuple[np.ndarray, np.ndarray]:
        """Batched exact search without filters: (indices [Q, k], scores [Q, k])."""
        q = _normalise(queries)
        scores = q @ self.vectors.T
        k = min(k, scores.shape[1])
        idx = np.argpartition(-scores, k - 1, axis=1)[:, :k]
        part = np.take_along_axis(scores, idx, axis=1)
        order = np.argsort(-part, axis=1)
        return np.take_along_axis(idx, order, axis=1), np.take_along_axis(part, order, axis=1)

    def remove(self, ids: list[str]) -> int:
        with self._lock:
            drop = {self.index[i] for i in ids if i in self.index}
            if not drop:
                return 0
            keep = [j for j in range(len(self.ids)) if j not in drop]
            self.ids = [self.ids[j] for j in keep]
            self.payloads = [self.payloads[j] for j in keep]
            self.vectors = self.vectors[keep]
            self.index = {vid: j for j, vid in enumerate(self.ids)}
            self._dirty = True
            return len(drop)

    def get(self, ids: list[str]) -> list[tuple[str, np.ndarray, dict[str, Any]]]:
        with self._lock:
            return [(i, self.vectors[self.index[i]].copy(), self.payloads[self.index[i]]) for i in ids
                    if i in self.index]

    def count(self) -> int:
        return len(self.ids)

    def all_ids(self) -> list[str]:
        return list(self.ids)

    # -- persistence (HDF5)
    def to_hdf5(self) -> bytes:
        import h5py

        buffer = io.BytesIO()
        with h5py.File(buffer, "w") as f:
            f.attrs["dim"] = self.dim
            f.attrs["backend"] = self.name
            f.create_dataset("vectors", data=self.vectors, compression="gzip", compression_opts=4)
            f.create_dataset("ids", data=np.array(self.ids, dtype=object), dtype=h5py.string_dtype())
            f.create_dataset("payloads", data=np.array([json.dumps(p, default=str) for p in self.payloads],
                                                      dtype=object), dtype=h5py.string_dtype())
        return buffer.getvalue()

    def from_hdf5(self, data: bytes) -> None:
        import h5py

        with h5py.File(io.BytesIO(data), "r") as f:
            if int(f.attrs["dim"]) != self.dim:
                log.warning("stored vectors have dimension %s, memory expects %s; starting empty",
                            f.attrs["dim"], self.dim)
                return
            self.vectors = np.asarray(f["vectors"][:], dtype=np.float32)
            self.ids = [s.decode() if isinstance(s, bytes) else str(s) for s in f["ids"][:]]
            self.payloads = [json.loads(s.decode() if isinstance(s, bytes) else s) for s in f["payloads"][:]]
        self.index = {vid: j for j, vid in enumerate(self.ids)}

    def save(self) -> None:
        if self.store is None or not self._dirty:
            return
        with self._lock:
            self.store.put(self.key, self.to_hdf5())
            self._dirty = False

    def load(self) -> None:
        if self.store is not None and self.store.exists(self.key):
            self.from_hdf5(self.store.get(self.key))


# ------------------------------------------------------------------------------------------------ IVF-PQ

class IVFPQVectorMemory(NumpyVectorMemory):
    """Inverted file + product quantisation.

    Vectors are assigned to the nearest of ``n_cells`` coarse centroids; the residual to that centroid is PQ-coded.
    A query visits the ``n_probe`` nearest cells, ranks their members by asymmetric PQ distance and re-ranks the
    best ``rerank`` exactly. Exact vectors are kept (HDF5) for re-ranking and index rebuilds; the in-memory search
    path touches only the codes until re-ranking. The index is (re)trained when the collection has grown by
    ``rebuild_growth`` since the last training.
    """

    name = "ivfpq"

    def __init__(self, dim: int, store: ObjectStore | None = None, collection: str = "memory",
                 n_cells: int | None = None, n_probe: int = 8, subspaces: int = 16, centroids: int = 64,
                 rerank: int = 64, rebuild_growth: float = 0.5, min_train: int = 256) -> None:
        self.n_cells_cfg = n_cells
        self.n_probe = n_probe
        self.subspaces = subspaces
        self.centroids_per_sub = centroids
        self.rerank = rerank
        self.rebuild_growth = rebuild_growth
        self.min_train = min_train
        self.coarse: np.ndarray | None = None
        self.assign = np.zeros(0, dtype=np.int32)
        self.codes = np.zeros((0, subspaces), dtype=np.uint8)
        self.pq = None
        self.trained_on = 0
        super().__init__(dim, store, collection)

    def train(self) -> None:
        from ..compression.neural_compression import ProductQuantiser, kmeans

        n = len(self.ids)
        if n < self.min_train:
            self.coarse, self.pq = None, None
            return
        cells = self.n_cells_cfg or int(max(4, min(1024, round(np.sqrt(n)))))
        rng = np.random.default_rng(0)
        sample = self.vectors[rng.choice(n, size=min(n, 20000), replace=False)]
        self.coarse = kmeans(sample, cells, iterations=20, seed=0)[0].astype(np.float32)
        assign = self._assign(self.vectors)
        residuals = self.vectors - self.coarse[assign]
        sub = self.subspaces
        while self.dim % sub:
            sub -= 1
        self.pq = ProductQuantiser(sub, min(self.centroids_per_sub, 256), seed=0).fit(
            residuals[rng.choice(n, size=min(n, 20000), replace=False)])
        self.assign = assign
        self.codes = self.pq.encode(residuals)
        self.trained_on = n

    def _assign(self, x: np.ndarray) -> np.ndarray:
        assert self.coarse is not None
        return np.argmax(x @ self.coarse.T, axis=1).astype(np.int32)

    def add(self, ids: list[str], vectors: np.ndarray, payloads: list[dict[str, Any]]) -> int:
        written = super().add(ids, vectors, payloads)
        with self._lock:
            n = len(self.ids)
            if self.coarse is None or n >= self.trained_on * (1 + self.rebuild_growth):
                self.train()
            else:
                # encode the new or replaced entries against the current index
                vecs = _normalise(vectors)
                assign = self._assign(vecs)
                codes = self.pq.encode(vecs - self.coarse[assign])
                if len(self.assign) < n:
                    pad = n - len(self.assign)
                    self.assign = np.concatenate([self.assign, np.zeros(pad, dtype=np.int32)])
                    self.codes = np.vstack([self.codes, np.zeros((pad, self.codes.shape[1]), dtype=self.codes.dtype)])
                for i, vid in enumerate(ids):
                    j = self.index[vid]
                    self.assign[j] = assign[i]
                    self.codes[j] = codes[i]
        return written

    def remove(self, ids: list[str]) -> int:
        with self._lock:
            drop = {self.index[i] for i in ids if i in self.index}
            removed = super().remove(ids)
            if removed and self.coarse is not None:
                keep = [j for j in range(len(self.assign)) if j not in drop]
                self.assign = self.assign[keep]
                self.codes = self.codes[keep]
            return removed

    def search(self, query: np.ndarray, k: int = 10, where: dict[str, Any] | None = None) -> list[VectorHit]:
        with self._lock:
            if self.coarse is None or self.pq is None:
                return super().search(query, k, where)
            q = _normalise(query)[0]
            cells = np.argsort(-(self.coarse @ q))[: self.n_probe]
            cand = np.flatnonzero(np.isin(self.assign, cells))
            if where:
                cand = np.array([i for i in cand if matches(self.payloads[i], where)], dtype=np.int64)
            if len(cand) == 0:
                return super().search(query, k, where) if where else []
            # asymmetric distance on residuals, per probed cell
            approx = np.empty(len(cand), dtype=np.float32)
            for cell in cells:
                members = np.flatnonzero(self.assign[cand] == cell)
                if len(members) == 0:
                    continue
                table = self.pq.distance_table(q - self.coarse[cell])
                codes = self.codes[cand[members]]
                approx[members] = table[np.arange(table.shape[0])[None, :], codes].sum(axis=1)
            short = cand[np.argsort(approx)[: max(k, self.rerank)]]
            exact = self.vectors[short] @ q
            order = np.argsort(-exact)[:k]
            return [VectorHit(self.ids[short[i]], float(exact[i]), self.payloads[short[i]]) for i in order]

    def from_hdf5(self, data: bytes) -> None:
        super().from_hdf5(data)
        self.train()

    def stats(self) -> dict[str, Any]:
        out = super().stats()
        if self.pq is not None and self.coarse is not None:
            out.update({"cells": len(self.coarse), "code_bytes_per_vector": int(self.codes.shape[1]),
                        "exact_bytes_per_vector": 4 * self.dim, "trained_on": self.trained_on})
        return out


# ------------------------------------------------------------------------------------------------ FAISS

class FaissVectorMemory(NumpyVectorMemory):
    """FAISS inner-product index over normalised vectors (flat below 50k entries, IVF-PQ above). Payloads and
    exact vectors persist through the HDF5 path of the numpy memory; the FAISS index is rebuilt on load."""

    name = "faiss"

    def __init__(self, dim: int, store: ObjectStore | None = None, collection: str = "memory",
                 ivf_threshold: int = 50000) -> None:
        import faiss  # noqa: F401 - fail early if missing

        self.ivf_threshold = ivf_threshold
        self._faiss_index = None
        super().__init__(dim, store, collection)

    def _rebuild(self) -> None:
        import faiss

        n = len(self.ids)
        if n >= self.ivf_threshold:
            cells = int(4 * np.sqrt(n))
            sub = 16
            while self.dim % sub:
                sub -= 1
            quantiser = faiss.IndexFlatIP(self.dim)
            index = faiss.IndexIVFPQ(quantiser, self.dim, cells, sub, 8, faiss.METRIC_INNER_PRODUCT)
            index.train(self.vectors)
            index.nprobe = 16
        else:
            index = faiss.IndexFlatIP(self.dim)
        if n:
            index.add(self.vectors)
        self._faiss_index = index

    def add(self, ids: list[str], vectors: np.ndarray, payloads: list[dict[str, Any]]) -> int:
        written = super().add(ids, vectors, payloads)
        with self._lock:
            self._rebuild()
        return written

    def remove(self, ids: list[str]) -> int:
        removed = super().remove(ids)
        if removed:
            self._rebuild()
        return removed

    def search(self, query: np.ndarray, k: int = 10, where: dict[str, Any] | None = None) -> list[VectorHit]:
        with self._lock:
            if self._faiss_index is None or not self.ids:
                return []
            q = _normalise(query)
            fetch = min(len(self.ids), k if not where else max(k * 20, 200))
            scores, idx = self._faiss_index.search(q, fetch)
            hits = []
            for score, i in zip(scores[0], idx[0]):
                if i < 0 or not matches(self.payloads[i], where):
                    continue
                hits.append(VectorHit(self.ids[i], float(score), self.payloads[i]))
                if len(hits) == k:
                    break
            if where and len(hits) < k:
                return NumpyVectorMemory.search(self, query, k, where)
            return hits

    def load(self) -> None:
        super().load()
        self._rebuild()


# ------------------------------------------------------------------------------------------------ Qdrant

class QdrantVectorMemory(VectorMemory):  # pragma: no cover - needs a Qdrant server
    """Qdrant over REST. Point ids are UUIDs derived from the memory id; the memory id is kept in the payload."""

    name = "qdrant"

    def __init__(self, dim: int, url: str, collection: str = "genii_memory", api_key: str | None = None,
                 timeout: float = 30.0) -> None:
        super().__init__(dim, None, collection)
        import httpx

        headers = {"api-key": api_key} if api_key else {}
        self.client = httpx.Client(base_url=url.rstrip("/"), headers=headers, timeout=timeout)
        self._ensure()

    def _ensure(self) -> None:
        r = self.client.get(f"/collections/{self.collection}")
        if r.status_code == 404:
            self.client.put(f"/collections/{self.collection}",
                            json={"vectors": {"size": self.dim, "distance": "Cosine"}}).raise_for_status()
        else:
            r.raise_for_status()

    @staticmethod
    def _pid(memory_id: str) -> str:
        return str(uuid.uuid5(uuid.NAMESPACE_URL, memory_id))

    @staticmethod
    def _filter(where: dict[str, Any] | None) -> dict[str, Any] | None:
        if not where:
            return None
        must = []
        for key, cond in where.items():
            if isinstance(cond, dict):
                must.append({"key": key, "range": {k: v for k, v in cond.items() if k in {"gte", "lte", "gt", "lt"}}})
            elif isinstance(cond, (list, tuple, set)):
                must.append({"key": key, "match": {"any": list(cond)}})
            else:
                must.append({"key": key, "match": {"value": cond}})
        return {"must": must}

    def add(self, ids: list[str], vectors: np.ndarray, payloads: list[dict[str, Any]]) -> int:
        vecs = _normalise(vectors)
        points = [{"id": self._pid(i), "vector": v.tolist(), "payload": {**p, "_memory_id": i}}
                  for i, v, p in zip(ids, vecs, payloads)]
        for start in range(0, len(points), 256):
            self.client.put(f"/collections/{self.collection}/points?wait=true",
                            json={"points": points[start:start + 256]}).raise_for_status()
        return len(points)

    def search(self, query: np.ndarray, k: int = 10, where: dict[str, Any] | None = None) -> list[VectorHit]:
        body: dict[str, Any] = {"vector": _normalise(query)[0].tolist(), "limit": k, "with_payload": True}
        flt = self._filter(where)
        if flt:
            body["filter"] = flt
        r = self.client.post(f"/collections/{self.collection}/points/search", json=body)
        r.raise_for_status()
        out = []
        for hit in r.json()["result"]:
            payload = dict(hit.get("payload") or {})
            out.append(VectorHit(payload.pop("_memory_id", str(hit["id"])), float(hit["score"]), payload))
        return out

    def remove(self, ids: list[str]) -> int:
        self.client.post(f"/collections/{self.collection}/points/delete?wait=true",
                         json={"points": [self._pid(i) for i in ids]}).raise_for_status()
        return len(ids)

    def get(self, ids: list[str]) -> list[tuple[str, np.ndarray, dict[str, Any]]]:
        r = self.client.post(f"/collections/{self.collection}/points",
                             json={"ids": [self._pid(i) for i in ids], "with_payload": True, "with_vector": True})
        r.raise_for_status()
        out = []
        for point in r.json()["result"]:
            payload = dict(point.get("payload") or {})
            out.append((payload.pop("_memory_id", str(point["id"])), np.asarray(point["vector"], np.float32), payload))
        return out

    def count(self) -> int:
        r = self.client.post(f"/collections/{self.collection}/points/count", json={"exact": True})
        r.raise_for_status()
        return int(r.json()["result"]["count"])


def make_vector_memory(settings: Any, store: ObjectStore, dim: int, collection: str = "memory") -> VectorMemory:
    backend = settings.storage.vector_backend
    if backend == "faiss":
        try:
            return FaissVectorMemory(dim, store, collection)
        except ImportError:
            log.warning("faiss is not installed; using the IVF-PQ memory")
            backend = "ivfpq"
    if backend == "qdrant":
        if not settings.storage.qdrant_url:
            raise ValueError("storage.qdrant_url is required for the qdrant vector backend")
        import os

        return QdrantVectorMemory(dim, settings.storage.qdrant_url, f"genii_{collection}",
                                  os.environ.get("QDRANT_API_KEY"))
    if backend == "ivfpq":
        return IVFPQVectorMemory(dim, store, collection)
    return NumpyVectorMemory(dim, store, collection)
