"""Comparing the meaning of short labels.

Three encoders share one interface, tried in this order: a Sentence Transformers model named in the
settings, a small PyTorch encoder trained on this machine from the form vocabulary, and a hashed
character encoder that needs nothing. A similarity can only ever *suggest* a mapping for review.
"""

from __future__ import annotations

import json
import random
import re
import zlib
from functools import lru_cache
from pathlib import Path
from typing import Any, Protocol

import numpy as np
from rapidfuzz import fuzz

from ..core.errors import NotConfigured, ValidationFailed
from ..forms.ontology import CONCEPTS, normalise

DIM = 512
Vectors = np.ndarray[Any, np.dtype[np.float32]]


class Encoder(Protocol):
    name: str

    def encode(self, texts: list[str]) -> Vectors:
        """Unit-length rows."""
        ...


def _features(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9]+", normalise(text) or text.lower())
    grams = [f"#{w}#"[i : i + n] for w in words for n in (3, 4) for i in range(max(len(w) + 3 - n, 1))]
    return [f"w:{w}" for w in words for _ in range(2)] + grams


@lru_cache(20_000)
def _hashed(text: str) -> bytes:
    v = np.zeros(DIM, np.float32)
    for f in _features(text):
        h = zlib.crc32(f.encode())
        v[h % DIM] += 1.0 if h & 0x80000000 else -1.0
    n = float(np.linalg.norm(v))
    return (v / n if n else v).tobytes()


class HashingEncoder:
    """Spelling-based: it finds shared words and word parts, not synonyms."""

    name = "hashing"

    def encode(self, texts: list[str]) -> Vectors:
        return (
            np.stack([np.frombuffer(_hashed(t), np.float32) for t in texts])
            if texts
            else np.zeros((0, DIM), np.float32)
        )


class SentenceTransformerEncoder:
    name = "sentence-transformers"

    def __init__(self, model: str) -> None:
        try:
            from sentence_transformers import SentenceTransformer
        except ImportError as exc:
            raise NotConfigured("semantic matching needs the 'semantic' extra (sentence-transformers)") from exc
        self._model = SentenceTransformer(model)

    def encode(self, texts: list[str]) -> Vectors:
        return np.asarray(self._model.encode(texts, normalize_embeddings=True), np.float32)


def _network(torch: Any) -> Any:
    return torch.nn.Sequential(
        torch.nn.Dropout(0.3), torch.nn.Linear(DIM, 192), torch.nn.GELU(), torch.nn.Dropout(0.2), torch.nn.Linear(192, 96)
    )  # fmt: skip


class NeuralLabelEncoder:
    """A two-layer PyTorch encoder over the hashed features, trained by ``train``."""

    name = "neural"

    def __init__(self, checkpoint: Path) -> None:
        import torch

        self._torch = torch
        saved = torch.load(checkpoint, weights_only=True)
        self.report: dict[str, Any] = json.loads(saved["report"])
        self._net = _network(torch)
        self._net.load_state_dict(saved["state"])
        self._net.eval()

    def encode(self, texts: list[str]) -> Vectors:
        with self._torch.no_grad():
            out = self._net(self._torch.from_numpy(HashingEncoder().encode(texts)))
            return np.asarray(self._torch.nn.functional.normalize(out, dim=-1).numpy(), np.float32)


def _corrupt(text: str, rng: random.Random) -> str:
    """The kinds of variation real forms show: reordering, filler words, dropped letters."""
    words = text.split()
    if len(words) > 1 and rng.random() < 0.3:
        rng.shuffle(words)
    if rng.random() < 0.4:
        words.insert(
            rng.randrange(len(words) + 1),
            rng.choice(["your", "supplier", "main", "details", "current", "full", "please"]),
        )
    if rng.random() < 0.3:
        i = rng.randrange(len(words))
        if len(words[i]) > 4:
            cut = rng.randrange(1, len(words[i]) - 1)
            words[i] = words[i][:cut] + words[i][cut + 1 :]
    return " ".join(words)


def train(
    checkpoint: Path, extra: dict[str, list[str]] | None = None, *, epochs: int = 160, seed: int = 7
) -> dict[str, Any]:
    """Train on known names for each concept and measure on names it has never seen.

    ``extra`` adds an organisation's approved label pairs. The result is compared with plain spelling
    similarity on the same held-out names; whichever is better is what the platform will use.
    """
    import torch

    names = {
        c: list(dict.fromkeys([c.replace("_", " "), *aliases, *(extra or {}).get(c, [])]))
        for c, (_, aliases) in CONCEPTS.items()
    }
    names = {c: a for c, a in names.items() if len(a) >= 3}
    if len(names) < 8:
        raise ValidationFailed("there is too little vocabulary to train on")
    rng = random.Random(seed)  # noqa: S311 - reproducible training, not security
    torch.manual_seed(seed)
    concepts = sorted(names)
    held: list[tuple[str, int]] = []
    known: dict[int, list[str]] = {}
    for i, c in enumerate(concepts):
        pool = names[c][:]
        rng.shuffle(pool)
        cut = max(1, len(pool) // 4)
        held += [(a, i) for a in pool[:cut]]
        known[i] = pool[cut:]
    base = HashingEncoder()
    net = _network(torch)
    centres = torch.nn.Parameter(torch.randn(len(concepts), 96) * 0.1)
    optimiser = torch.optim.AdamW([*net.parameters(), centres], lr=3e-3, weight_decay=1e-2)
    norm = torch.nn.functional.normalize
    rows = [(a, i) for i, items in known.items() for a in items]
    labels = torch.tensor([i for _, i in rows])
    for _ in range(epochs):
        x = torch.from_numpy(base.encode([_corrupt(a, rng) for a, _ in rows]))
        loss = torch.nn.functional.cross_entropy(
            norm(net(x), dim=-1) @ norm(centres, dim=-1).T * 14.0, labels, label_smoothing=0.05
        )
        optimiser.zero_grad()
        loss.backward()
        optimiser.step()
    net.eval()

    def accuracy(score: Any) -> float:
        return sum(score(a) == i for a, i in held) / len(held)

    with torch.no_grad():
        vectors = {i: norm(net(torch.from_numpy(base.encode(items))), dim=-1) for i, items in known.items()}

        def neural(a: str) -> int:
            v = norm(net(torch.from_numpy(base.encode([a]))), dim=-1)[0]
            return max(vectors, key=lambda i: float((vectors[i] @ v).max()))

        def spelling(a: str) -> int:
            n = normalise(a)
            return max(known, key=lambda i: max(fuzz.token_sort_ratio(n, normalise(k)) for k in known[i]))

        report = {
            "concepts": len(concepts), "training_names": len(rows), "held_out_names": len(held), "neural_accuracy": round(accuracy(neural), 3),
            "spelling_accuracy": round(accuracy(spelling), 3), "parameters": sum(p.numel() for p in net.parameters()),
        }  # fmt: skip
    checkpoint.parent.mkdir(parents=True, exist_ok=True)
    torch.save({"state": net.state_dict(), "report": json.dumps(report)}, checkpoint)
    return report


class LabelMatcher:
    """The ``LabelSimilarity`` the form engine consults for labels the vocabulary does not know."""

    def __init__(self, encoder: Encoder) -> None:
        self.encoder = encoder
        self._cache: dict[str, Vectors] = {}

    def _vector(self, text: str) -> Vectors:
        if text not in self._cache:
            self._cache[text] = self.encoder.encode([text])[0]
        return self._cache[text]

    def similarity(self, a: str, b: str) -> float:
        return max(0.0, float(self._vector(a) @ self._vector(b)))

    def score(self, query: str, texts: list[str]) -> list[float]:
        return [self.similarity(query, t) for t in texts]


def choose_encoder(models_dir: Path, sentence_model: str | None) -> Encoder:
    if sentence_model:
        return SentenceTransformerEncoder(sentence_model)
    checkpoint = models_dir / "label-encoder.pt"
    if checkpoint.exists():
        try:
            encoder = NeuralLabelEncoder(checkpoint)
        except ImportError:
            return HashingEncoder()
        if encoder.report["neural_accuracy"] > encoder.report["spelling_accuracy"]:
            return encoder
    return HashingEncoder()
