"""Entity resolution: decide which mentions, within and across datasets, name the same entity.

Mentions are normalised (case, accents, articles, plurals), grouped by blocking keys (prefix and tokens), and
compared with Jaro-Winkler on the normalised names, token overlap and embedding similarity. Names that differ in
any number ("Boeing 737" / "Boeing 747") are never merged. Accepted pairs are joined with union-find; the most
frequent surface form becomes the canonical label and the rest become aliases.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..common.text import jaro_winkler, normalise_name

DIGITS = re.compile(r"\d+(?:\.\d+)?")


@dataclass
class ResolutionResult:
    canonical: dict[str, str]  # mention -> canonical mention
    clusters: list[list[str]] = field(default_factory=list)
    merges: list[dict[str, Any]] = field(default_factory=list)


def _blocks(key: str) -> set[str]:
    tokens = [t for t in key.split() if len(t) >= 3]
    out = {"p:" + key[:3]}
    out.update("t:" + t for t in tokens)
    return out


def _compatible(a: str, b: str) -> bool:
    if DIGITS.findall(a) != DIGITS.findall(b):
        return False
    la, lb = len(a), len(b)
    return min(la, lb) / max(la, lb) >= 0.75


def similarity(a: str, b: str, emb_a: np.ndarray | None = None, emb_b: np.ndarray | None = None) -> float:
    jw = jaro_winkler(a, b)
    ta, tb = set(a.split()), set(b.split())
    tok = len(ta & tb) / max(1, len(ta | tb))
    score = max(jw, 0.5 * jw + 0.5 * tok)
    if emb_a is not None and emb_b is not None:
        score = 0.7 * score + 0.3 * float(emb_a @ emb_b)
    return score


class EntityResolver:
    def __init__(self, threshold: float = 0.9, embedder: Any = None) -> None:
        self.threshold = threshold
        self.embedder = embedder

    def resolve(self, mentions: list[str], known: list[str] | None = None) -> ResolutionResult:
        """Cluster ``mentions``; ``known`` names (e.g. existing graph labels) take precedence as canonical forms."""
        counts = Counter(m.strip() for m in mentions if m and m.strip())
        known = [k for k in (known or []) if k]
        surface = list(dict.fromkeys([*known, *counts]))
        keys = [normalise_name(s) for s in surface]
        unique_keys = list(dict.fromkeys(keys))
        index = {k: i for i, k in enumerate(unique_keys)}
        parent = list(range(len(unique_keys)))

        def find(i: int) -> int:
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i

        emb = self.embedder.encode(unique_keys) if self.embedder is not None and unique_keys else None
        blocks: dict[str, list[int]] = {}
        for i, key in enumerate(unique_keys):
            for b in _blocks(key):
                blocks.setdefault(b, []).append(i)
        merges = []
        compared: set[tuple[int, int]] = set()
        for members in blocks.values():
            if len(members) < 2 or len(members) > 300:
                continue
            for x in range(len(members)):
                for y in range(x + 1, len(members)):
                    i, j = members[x], members[y]
                    if (i, j) in compared or find(i) == find(j):
                        continue
                    compared.add((i, j))
                    a, b = unique_keys[i], unique_keys[j]
                    if not _compatible(a, b):
                        continue
                    score = similarity(a, b, emb[i] if emb is not None else None, emb[j] if emb is not None else None)
                    if score >= self.threshold:
                        parent[find(j)] = find(i)
                        merges.append({"a": a, "b": b, "score": round(score, 4)})
        groups: dict[int, list[str]] = {}
        for s, k in zip(surface, keys):
            groups.setdefault(find(index[k]), []).append(s)
        canonical: dict[str, str] = {}
        clusters = []
        known_set = set(known)
        for members in groups.values():
            members = list(dict.fromkeys(members))
            preferred = [m for m in members if m in known_set]
            label = preferred[0] if preferred else max(members, key=lambda m: (counts.get(m, 0), -len(m)))
            for m in members:
                canonical[m] = label
            if len(members) > 1:
                clusters.append(members)
        return ResolutionResult(canonical, clusters, merges)
