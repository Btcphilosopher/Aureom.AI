"""Finds stored problems by meaning."""

from __future__ import annotations

import re
import zlib
from typing import Any, Protocol

import numpy as np
from sqlalchemy import Float, select
from sqlalchemy.orm import Session

from ..core.config import EmbeddingSettings
from ..infrastructure.inference_client import InferenceClient


class Embedder(Protocol):
    async def embed(self, texts: list[str]) -> list[np.ndarray]:
        """One vector of length one for each text."""

    async def close(self) -> None: ...


class HashingEmbedder:
    """Words, word pairs and parts of words hashed into a vector. Finds similar wording, not similar meaning.

    Numbers are replaced by a mark: the same problem with other numbers is the same kind of problem.
    """

    def __init__(self, dimensions: int) -> None:
        self.dimensions = dimensions

    def _vector(self, text: str) -> np.ndarray:
        words = re.findall(r"[^\W\d_]+|\d+(?:[.,]\d+)*", text.lower())
        words = ["#" if w[0].isdigit() else w for w in words]
        features: dict[str, float] = {}
        for word in words:
            features[word] = features.get(word, 0) + (0.3 if len(word) <= 3 else 1.0)
            for i in range(len(word) - 3):
                part = f"~{word[i : i + 4]}"
                features[part] = features.get(part, 0) + 0.25
        for a, b in zip(words, words[1:], strict=False):
            features[f"{a} {b}"] = features.get(f"{a} {b}", 0) + 0.5
        vector = np.zeros(self.dimensions, dtype=np.float32)
        for feature, weight in features.items():
            code = zlib.crc32(feature.encode())
            vector[code % self.dimensions] += (1 if code >> 31 else -1) * np.log1p(weight)
        return _unit(vector)

    async def embed(self, texts: list[str]) -> list[np.ndarray]:
        return [self._vector(t) for t in texts]

    async def close(self) -> None:
        return None


class ServerEmbedder:
    """An embedding model behind /v1/embeddings."""

    def __init__(self, settings: EmbeddingSettings) -> None:
        self.settings = settings
        self.client = InferenceClient(settings.base_url, None, 60, 2)

    async def embed(self, texts: list[str]) -> list[np.ndarray]:
        reply = await self.client.post("/embeddings", {"model": self.settings.model, "input": texts})
        rows = sorted(reply["data"], key=lambda r: r["index"])
        vectors = [np.asarray(r["embedding"], dtype=np.float32) for r in rows]
        if any(len(v) != self.settings.dimensions for v in vectors):
            raise ValueError(f"The embedding model gives {len(vectors[0])} dimensions, the database holds {self.settings.dimensions}")
        return [_unit(v) for v in vectors]

    async def close(self) -> None:
        await self.client.close()


def _unit(vector: np.ndarray) -> np.ndarray:
    length = float(np.linalg.norm(vector))
    return vector / length if length else vector


def build_embedder(settings: EmbeddingSettings) -> Embedder:
    if settings.dimensions != 384:
        raise ValueError("The vector columns have 384 dimensions; use an embedding model with 384")
    return ServerEmbedder(settings) if settings.backend == "openai" else HashingEmbedder(settings.dimensions)


def search(
    session: Session, table: Any, vector: np.ndarray, limit: int, min_similarity: float, *conditions: Any
) -> list[tuple[Any, float]]:
    """The nearest rows with their cosine similarity, nearest first."""
    if session.get_bind().dialect.name == "postgresql":
        distance = table.embedding.op("<=>", return_type=Float())(vector)
        rows = session.execute(select(table, distance).where(*conditions).order_by(distance).limit(limit)).all()
        return [(row, 1 - float(d)) for row, d in rows if 1 - float(d) >= min_similarity]
    candidates = list(session.scalars(select(table).where(*conditions)))
    if not candidates:
        return []
    similarity = np.stack([c.embedding for c in candidates]) @ vector
    order = np.argsort(-similarity)[:limit]
    return [(candidates[i], float(similarity[i])) for i in order if similarity[i] >= min_similarity]


def recall_text(problem: str, approach: str, answer: str) -> str:
    """A verified solution as it is shown to the model."""
    return f"{problem[:500]} Approach: {approach[:300]} Answer: {answer[:200]}"
