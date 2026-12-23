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
    # Pairs whose embeddings are close but whose names differ: reported for review, never merged automatically.
    candidates: list[dict[str, Any]] = field(default_factory=list)


def _blocks(key: str) -> set[str]:
    tokens = [t for t in key.split() if len(t) >= 3]
    out = {"p:" + key[:3], "s:" + spelling_key(key)}
    out.update("t:" + t for t in tokens)
    return out


def _compatible(a: str, b: str) -> bool:
    if DIGITS.findall(a) != DIGITS.findall(b):
        return False
    la, lb = len(a), len(b)
    return min(la, lb) / max(la, lb) >= 0.75


SPELLING_RULES = [
    (re.compile(r"(\w{3,})ium\b"), r"\1um"),          # aluminium / aluminum, caesium / cesium (with ae below)
    (re.compile(r"ph"), "f"),                           # sulphur / sulfur
    (re.compile(r"(\w{2,})our\b"), r"\1or"),           # colour / color
    (re.compile(r"(\w{3,})is(e|ed|es|ing|ation)\b"), r"\1iz\2"),  # vaporisation / vaporization
    (re.compile(r"(\w{2,})ys(e|ed|es|is)\b"), r"\1yz\2"),
    (re.compile(r"(\w{2,})tre\b"), r"\1ter"),           # metre / meter, litre / liter
    (re.compile(r"ae"), "e"),                           # caesium / cesium
    (re.compile(r"(\w)\1"), r"\1"),                     # doubled letters: modelling / modeling
]


def spelling_key(name: str) -> str:
    """British and American spellings of a name map to the same key."""
    key = name.lower()
    for pattern, repl in SPELLING_RULES:
        key = pattern.sub(repl, key)
    return key


def edit_distance(a: str, b: str, limit: int = 3) -> int:
    """Levenshtein distance, stopping early once it exceeds ``limit``."""
    if abs(len(a) - len(b)) > limit:
        return limit + 1
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + (ca != cb)))
        if min(current) > limit:
            return limit + 1
        previous = current
    return previous[-1]


def _token_similarity(a: str, b: str) -> float:
    if a == b or spelling_key(a) == spelling_key(b):
        return 1.0
    jw = jaro_winkler(a, b)
    # One edit in a long word is a typo; anything more, or any edit in a short word, is a different word
    # (conductivity / conductance, silver / sliver).
    if min(len(a), len(b)) >= 8 and edit_distance(a, b, 1) <= 1:
        return jw
    return min(jw, 0.85)


def similarity(a: str, b: str) -> float:
    """Similarity of two normalised names in [0, 1].

    Spelling variants score 1. Names are compared word by word: every word must match another word (exactly, as a
    spelling variant, or as a one-letter typo of a long word), so 'carbon steel' and 'carbon steel alloy' or
    'thermal conductivity' and 'thermal conductance' stay apart. Embeddings can only lower confidence here, never
    merge names: closeness in embedding space is not evidence that two names denote one entity, so the resolver
    only reports such pairs as candidates."""
    if spelling_key(a) == spelling_key(b):
        return 1.0
    ta, tb = a.split(), b.split()
    if not ta or not tb:
        return 0.0
    if len(ta) != len(tb):
        score = min(0.85, jaro_winkler(a, b))
    else:
        remaining = list(tb)
        scores = []
        for token in ta:
            best = max(remaining, key=lambda t: _token_similarity(token, t))
            scores.append(_token_similarity(token, best))
            remaining.remove(best)
        score = min(scores) if min(scores) < 0.9 else float(np.mean(scores))
    return score


class EntityResolver:
    def __init__(self, threshold: float = 0.9, embedder: Any = None, candidate_cosine: float = 0.9) -> None:
        self.threshold = threshold
        self.embedder = embedder
        self.candidate_cosine = candidate_cosine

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
        candidates: list[dict[str, Any]] = []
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
                    score = similarity(a, b)
                    if score >= self.threshold:
                        parent[find(j)] = find(i)
                        merges.append({"a": a, "b": b, "score": round(score, 4)})
                    elif emb is not None and " " in a and " " in b:
                        cosine = float(emb[i] @ emb[j])
                        if cosine >= self.candidate_cosine:
                            candidates.append({"a": a, "b": b, "score": round(score, 4), "cosine": round(cosine, 4)})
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
        return ResolutionResult(canonical, clusters, merges, candidates)
