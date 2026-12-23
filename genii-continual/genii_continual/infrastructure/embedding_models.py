"""Embedding models used for semantic compression, entity resolution and vector memory.

* ``HashingEmbedder``: deterministic feature hashing of words, word pairs and character trigrams with optional IDF,
  folded into a dense vector by signed multi-hash (a count sketch). Needs no training and no downloads.
* ``LearnedEmbedder``: an ``EmbeddingBag`` over the same hashed features, trained contrastively (InfoNCE) on the
  records and knowledge of each cycle; this is the "update embeddings" step of the training stage.
* ``SentenceTransformerEmbedder``: adapter for a Sentence Transformers model from a local path or model id.
"""

from __future__ import annotations

import io
import math
import zlib
from abc import ABC, abstractmethod
from collections.abc import Sequence

import numpy as np

from ..common.hashing import sha256_json
from ..common.text import STOPWORDS, normalise_name, tokenize

FEATURE_SPACE = 1 << 20


def _crc(text: str, salt: int) -> int:
    return zlib.crc32(text.encode("utf-8"), salt)


def text_features(text: str) -> dict[int, float]:
    """Hashed sparse features: unigrams, bigrams of content words, and character trigrams of each word."""
    tokens = tokenize(text)
    counts: dict[int, float] = {}

    def add(feature: str, weight: float) -> None:
        idx = _crc(feature, 0x5EED) % FEATURE_SPACE
        counts[idx] = counts.get(idx, 0.0) + weight

    content = [t for t in tokens if t not in STOPWORDS]
    for tok in tokens:
        add("w:" + tok, 1.0 if tok not in STOPWORDS else 0.25)
    for a, b in zip(content, content[1:]):
        add("b:" + a + " " + b, 0.7)
    for tok in content:
        stem = normalise_name(tok)
        if stem != tok:
            add("w:" + stem, 0.5)
        padded = f"<{tok}>"
        for i in range(len(padded) - 2):
            add("c:" + padded[i:i + 3], 0.15)
    return {k: 1.0 + math.log(v) if v >= 1.0 else v for k, v in counts.items()}


class Embedder(ABC):
    name: str = "embedder"
    dim: int

    @abstractmethod
    def encode(self, texts: Sequence[str]) -> np.ndarray:
        """L2-normalised float32 matrix with one row per text."""

    def fingerprint(self) -> str:
        return sha256_json({"name": self.name, "dim": self.dim})[:12]

    def fit(self, texts: Sequence[str]) -> None:  # noqa: B027 - optional hook
        """Update corpus statistics (no-op for embedders without any)."""

    def state_bytes(self) -> bytes:
        return b""

    def load_state_bytes(self, data: bytes) -> None:  # noqa: B027 - optional hook
        pass


def _normalise_rows(m: np.ndarray) -> np.ndarray:
    norms = np.linalg.norm(m, axis=1, keepdims=True)
    norms[norms == 0] = 1.0
    return (m / norms).astype(np.float32)


class HashingEmbedder(Embedder):
    name = "hashing"

    def __init__(self, dim: int = 256, hashes: int = 2) -> None:
        self.dim = dim
        self.hashes = hashes
        self.doc_freq = np.zeros(FEATURE_SPACE, dtype=np.int32)
        self.n_docs = 0
        rng = np.random.default_rng(0xE3BED)
        self._slots = rng.integers(0, dim, size=(hashes, 1 << 16), dtype=np.int64)
        self._signs = rng.choice(np.array([-1.0, 1.0], dtype=np.float32), size=(hashes, 1 << 16))

    def fit(self, texts: Sequence[str]) -> None:
        for text in texts:
            idx = np.fromiter(text_features(text).keys(), dtype=np.int64)
            self.doc_freq[idx] += 1
            self.n_docs += 1

    def _idf(self, idx: np.ndarray) -> np.ndarray:
        if self.n_docs == 0:
            return np.ones(len(idx), dtype=np.float32)
        return (np.log((1 + self.n_docs) / (1 + self.doc_freq[idx])) + 1.0).astype(np.float32)

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        out = np.zeros((len(texts), self.dim), dtype=np.float32)
        for row, text in enumerate(texts):
            feats = text_features(text)
            if not feats:
                continue
            idx = np.fromiter(feats.keys(), dtype=np.int64)
            w = np.fromiter(feats.values(), dtype=np.float32) * self._idf(idx)
            low = idx & 0xFFFF
            for h in range(self.hashes):
                np.add.at(out[row], self._slots[h, low ^ ((idx >> 16) * (h + 1) & 0xFFFF)], w * self._signs[h, low])
        return _normalise_rows(out)

    def fingerprint(self) -> str:
        return sha256_json({"name": self.name, "dim": self.dim, "hashes": self.hashes, "docs": self.n_docs})[:12]

    def state_bytes(self) -> bytes:
        buffer = io.BytesIO()
        np.savez_compressed(buffer, doc_freq=self.doc_freq, n_docs=np.array([self.n_docs]))
        return buffer.getvalue()

    def load_state_bytes(self, data: bytes) -> None:
        if not data:
            return
        arrays = np.load(io.BytesIO(data))
        self.doc_freq = arrays["doc_freq"].astype(np.int32)
        self.n_docs = int(arrays["n_docs"][0])


class LearnedEmbedder(Embedder):
    """Trainable embedding over hashed features; initialised as a random projection so it is usable untrained."""

    name = "learned"

    def __init__(self, dim: int = 256, buckets: int = 1 << 15, seed: int = 0) -> None:
        import torch

        self.dim = dim
        self.buckets = buckets
        generator = torch.Generator().manual_seed(seed)
        self.bag = torch.nn.EmbeddingBag(buckets, dim, mode="sum")
        with torch.no_grad():
            self.bag.weight.copy_(torch.randn(buckets, dim, generator=generator) / math.sqrt(dim))
        self.steps_trained = 0

    def _batch(self, texts: Sequence[str]):  # noqa: ANN202
        import torch

        indices: list[int] = []
        weights: list[float] = []
        offsets: list[int] = []
        for text in texts:
            offsets.append(len(indices))
            feats = text_features(text)
            if not feats:
                feats = {0: 0.0}
            indices.extend(k % self.buckets for k in feats)
            weights.extend(feats.values())
        return (torch.tensor(indices, dtype=torch.long), torch.tensor(offsets, dtype=torch.long),
                torch.tensor(weights, dtype=torch.float32))

    def forward(self, texts: Sequence[str]):  # noqa: ANN201
        import torch

        idx, off, w = self._batch(texts)
        return torch.nn.functional.normalize(self.bag(idx, off, per_sample_weights=w), dim=1)

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        import torch

        if not texts:
            return np.zeros((0, self.dim), dtype=np.float32)
        out = []
        with torch.no_grad():
            for start in range(0, len(texts), 512):
                out.append(self.forward(texts[start:start + 512]).numpy())
        return np.concatenate(out).astype(np.float32)

    def train_contrastive(self, anchors: Sequence[str], positives: Sequence[str], epochs: int = 3,
                          batch_size: int = 64, lr: float = 0.01, temperature: float = 0.07, seed: int = 0) -> list[float]:
        """InfoNCE: each anchor should be closest to its own positive among the batch."""
        import torch

        if len(anchors) < 2:
            return []
        optimiser = torch.optim.Adam(self.bag.parameters(), lr=lr)
        rng = np.random.default_rng(seed)
        losses: list[float] = []
        n = len(anchors)
        for _ in range(epochs):
            order = rng.permutation(n)
            for start in range(0, n, batch_size):
                ids = order[start:start + batch_size]
                if len(ids) < 2:
                    continue
                a = self.forward([anchors[i] for i in ids])
                p = self.forward([positives[i] for i in ids])
                logits = a @ p.T / temperature
                target = torch.arange(len(ids))
                loss = (torch.nn.functional.cross_entropy(logits, target)
                        + torch.nn.functional.cross_entropy(logits.T, target)) / 2
                optimiser.zero_grad()
                loss.backward()
                optimiser.step()
                losses.append(float(loss))
                self.steps_trained += 1
        return losses

    def fingerprint(self) -> str:
        return sha256_json({"name": self.name, "dim": self.dim, "steps": self.steps_trained})[:12]

    def state_bytes(self) -> bytes:
        import torch

        buffer = io.BytesIO()
        torch.save({"weight": self.bag.weight.detach().clone(), "steps": self.steps_trained}, buffer)
        return buffer.getvalue()

    def load_state_bytes(self, data: bytes) -> None:
        import torch

        if not data:
            return
        state = torch.load(io.BytesIO(data), weights_only=True)
        with torch.no_grad():
            self.bag.weight.copy_(state["weight"])
        self.steps_trained = int(state["steps"])


class SentenceTransformerEmbedder(Embedder):  # pragma: no cover - needs a downloaded model
    name = "sentence_transformers"

    def __init__(self, model_name: str) -> None:
        from sentence_transformers import SentenceTransformer

        self.model_name = model_name
        self.model = SentenceTransformer(model_name)
        self.dim = int(self.model.get_sentence_embedding_dimension())

    def encode(self, texts: Sequence[str]) -> np.ndarray:
        return np.asarray(self.model.encode(list(texts), normalize_embeddings=True), dtype=np.float32)

    def fingerprint(self) -> str:
        return sha256_json({"name": self.name, "model": self.model_name})[:12]


def make_embedder(settings) -> Embedder:  # noqa: ANN001
    cfg = settings.embeddings
    if cfg.backend == "sentence_transformers":
        if not cfg.model_name:
            raise ValueError("embeddings.model_name is required for sentence_transformers")
        return SentenceTransformerEmbedder(cfg.model_name)
    if cfg.backend == "learned":
        return LearnedEmbedder(cfg.dim, seed=settings.seed)
    return HashingEmbedder(cfg.dim)
