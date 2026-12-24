"""Semantic compression: group records that state the same concept, keep one canonical statement per concept, and
store every other record as an exact edit script against it, together with the facts that make it different.

Nothing is deleted. The edit scripts make the representation lossless (every record is reconstructed and checked),
the provenance of each member is kept, and the "exceptions" (numbers, units, names and negations that differ
from the canonical statement) are lifted out so a lossy concept view can still answer what is special about each
record.
"""

from __future__ import annotations

import difflib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from ..common.hashing import sha256_text
from ..common.text import STOPWORDS
from ..compression.lossless_compression import compress_bytes

TOKEN_RE = re.compile(r"\s+|\w+(?:[.,]\d+)*|[^\w\s]", re.UNICODE)
NEGATIONS = {"not", "no", "never", "without", "cannot", "neither", "nor", "except"}


def reversible_tokens(text: str) -> list[str]:
    tokens = TOKEN_RE.findall(text)
    assert "".join(tokens) == text, "tokeniser must be reversible"
    return tokens


def edit_script(canonical: list[str], member: list[str]) -> list[list[Any]]:
    """Compact opcodes turning canonical tokens into member tokens: [i1, i2, replacement-tokens] for every change."""
    ops = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(a=canonical, b=member, autojunk=False).get_opcodes():
        if tag != "equal":
            ops.append([i1, i2, member[j1:j2]])
    return ops


def apply_script(canonical: list[str], ops: list[list[Any]]) -> str:
    out: list[str] = []
    pos = 0
    for i1, i2, replacement in ops:
        out.extend(canonical[pos:i1])
        out.extend(replacement)
        pos = i2
    out.extend(canonical[pos:])
    return "".join(out)


def _informative(token: str) -> bool:
    t = token.strip()
    if not t or not re.match(r"\w", t):
        return t in {"%", "°"}
    return (any(c.isdigit() for c in t) or t.lower() in NEGATIONS or (t[0].isupper() and t.lower() not in STOPWORDS)
            or len(t) >= 9)


@dataclass
class ConceptMember:
    record_id: str
    dataset_id: str | None
    similarity: float
    ops: list[list[Any]]
    exceptions: list[str]


@dataclass
class Concept:
    concept_id: str
    label: str
    keywords: list[str]
    canonical_record_id: str
    canonical_text: str
    members: list[ConceptMember] = field(default_factory=list)
    datasets: list[str] = field(default_factory=list)

    @property
    def size(self) -> int:
        return 1 + len(self.members)


@dataclass
class SemanticCompressionResult:
    concepts: list[Concept]
    singletons: list[str]  # record ids that matched no concept (stored as themselves)
    original_bytes: int
    structural_bytes: int
    original_zstd_bytes: int
    compressed_zstd_bytes: int
    lossless_verified: bool
    semantic_retention: float  # lossy concept view: mean cosine(member, canonical + exceptions)
    retrieval_accuracy: float  # nearest canonical is the member's own concept
    redundancy: float  # share of records that belong to a multi-record concept
    details: dict[str, Any] = field(default_factory=dict)

    @property
    def ratio(self) -> float:
        """Raw text bytes over the compressed concept representation."""
        return self.original_bytes / max(1, self.compressed_zstd_bytes)

    @property
    def gain_over_zstd(self) -> float:
        """How much smaller than Zstandard on the raw text alone (above 1 means the concepts helped)."""
        return self.original_zstd_bytes / max(1, self.compressed_zstd_bytes)

    def to_payload(self, texts: dict[str, str]) -> dict[str, Any]:
        return {"concepts": [asdict(c) for c in self.concepts],
                "singletons": [{"record_id": r, "text": texts[r]} for r in self.singletons]}


def _neighbours(emb: np.ndarray, threshold: float, block: int = 2048) -> list[np.ndarray]:
    """For every row, the indices of rows with cosine similarity >= threshold (excluding itself)."""
    n = len(emb)
    out: list[np.ndarray] = []
    if n <= 12000:
        for start in range(0, n, block):
            sims = emb[start:start + block] @ emb.T
            for r in range(sims.shape[0]):
                i = start + r
                idx = np.flatnonzero(sims[r] >= threshold)
                out.append(idx[idx != i])
        return out
    # random-hyperplane LSH for large inputs: 8 bands of 12 bits
    rng = np.random.default_rng(0)
    planes = rng.normal(size=(emb.shape[1], 96)).astype(np.float32)
    bits = (emb @ planes > 0).astype(np.uint8)
    candidates: list[set[int]] = [set() for _ in range(n)]
    for b in range(8):
        keys = np.packbits(bits[:, b * 12:(b + 1) * 12], axis=1)
        buckets: dict[bytes, list[int]] = {}
        for i, key in enumerate(keys):
            buckets.setdefault(key.tobytes(), []).append(i)
        for members in buckets.values():
            if 1 < len(members) <= 400:
                for i in members:
                    candidates[i].update(members)
    for i in range(n):
        cand = np.array(sorted(candidates[i] - {i}), dtype=np.int64)
        if cand.size:
            sims = emb[cand] @ emb[i]
            cand = cand[sims >= threshold]
        out.append(cand)
    return out


def semantic_compress(record_ids: list[str], texts: list[str], embedder: Any, threshold: float = 0.72,
                      min_cluster_size: int = 2, dataset_ids: list[str | None] | None = None,
                      level: int = 19) -> SemanticCompressionResult:
    n = len(texts)
    dataset_ids = dataset_ids or [None] * n
    if n == 0:
        return SemanticCompressionResult([], [], 0, 0, 0, 0, True, 1.0, 1.0, 0.0)
    emb = embedder.encode(texts)
    neighbours = _neighbours(emb, threshold)
    degree = np.array([len(nb) for nb in neighbours])
    assigned = np.full(n, -1, dtype=np.int64)
    leaders: list[int] = []
    # Leader clustering: the best-connected unassigned record becomes canonical and takes its unassigned neighbours.
    # Every member is within the threshold of its canonical, so concepts cannot drift through chains.
    for i in np.argsort(-degree, kind="stable"):
        if assigned[i] >= 0:
            continue
        free = [j for j in neighbours[i] if assigned[j] < 0]
        if len(free) + 1 < min_cluster_size:
            continue
        cluster_index = len(leaders)
        leaders.append(int(i))
        assigned[i] = cluster_index
        assigned[np.array(free, dtype=np.int64)] = cluster_index

    concepts: list[Concept] = []
    token_cache = [reversible_tokens(t) for t in texts]
    lossless = True
    retention_scores: list[float] = []
    lossy_views: list[str] = []
    lossy_members: list[int] = []
    for cluster_index, leader in enumerate(leaders):
        member_idx = [j for j in np.flatnonzero(assigned == cluster_index) if j != leader]
        canonical_tokens = token_cache[leader]
        canonical_set = {t.lower() for t in canonical_tokens}
        members: list[ConceptMember] = []
        keyword_counts: Counter[str] = Counter()
        for j in [leader, *member_idx]:
            keyword_counts.update({t.lower() for t in token_cache[j] if re.match(r"\w", t) and
                                   t.lower() not in STOPWORDS and len(t) > 2})
        for j in member_idx:
            ops = edit_script(canonical_tokens, token_cache[j])
            if apply_script(canonical_tokens, ops) != texts[j]:
                lossless = False
            exceptions = sorted({tok for _, _, rep in ops for tok in rep if _informative(tok) and
                                 tok.lower() not in canonical_set})
            members.append(ConceptMember(record_ids[j], dataset_ids[j], float(emb[leader] @ emb[j]), ops, exceptions))
            lossy_views.append(texts[leader] + " " + " ".join(exceptions))
            lossy_members.append(j)
        size = len(member_idx) + 1
        keywords = [w for w, c in keyword_counts.most_common(8) if c >= max(1, size // 2)][:6]
        label = " ".join(keywords[:3]) or texts[leader][:40]
        concepts.append(Concept(
            concept_id="cpt_" + sha256_text(texts[leader])[:14], label=label, keywords=keywords,
            canonical_record_id=record_ids[leader], canonical_text=texts[leader], members=members,
            datasets=sorted({d for d in [dataset_ids[leader], *[dataset_ids[j] for j in member_idx]] if d})))

    if lossy_members:
        view_emb = embedder.encode(lossy_views)
        retention_scores = [float(view_emb[k] @ emb[j]) for k, j in enumerate(lossy_members)]
    singletons = [record_ids[i] for i in range(n) if assigned[i] < 0]

    # Retrieval through the compressed index: the nearest canonical statement must be the member's own concept.
    if leaders:
        canon = emb[np.array(leaders)]
        clustered = np.flatnonzero(assigned >= 0)
        nearest = np.argmax(emb[clustered] @ canon.T, axis=1)
        retrieval = float(np.mean(nearest == assigned[clustered]))
    else:
        retrieval = 1.0

    texts_by_id = dict(zip(record_ids, texts))
    payload = json.dumps(SemanticCompressionResult(concepts, singletons, 0, 0, 0, 0, lossless, 0, 0, 0)
                         .to_payload(texts_by_id), separators=(",", ":"), ensure_ascii=False).encode()
    raw = "\n".join(texts).encode()
    return SemanticCompressionResult(
        concepts=concepts, singletons=singletons, original_bytes=len(raw), structural_bytes=len(payload),
        original_zstd_bytes=len(compress_bytes(raw, "zstd", level)),
        compressed_zstd_bytes=len(compress_bytes(payload, "zstd", level)), lossless_verified=lossless,
        semantic_retention=float(np.mean(retention_scores)) if retention_scores else 1.0,
        retrieval_accuracy=retrieval, redundancy=float(np.mean(assigned >= 0)),
        details={"concepts": len(concepts), "records": n, "threshold": threshold,
                 "largest_concept": max((c.size for c in concepts), default=0),
                 "exceptions": sum(len(m.exceptions) for c in concepts for m in c.members)},
    )


def reconstruct(payload: dict[str, Any]) -> dict[str, str]:
    """Every record's exact text from a stored semantic-compression payload."""
    out: dict[str, str] = {}
    for concept in payload["concepts"]:
        canonical = concept["canonical_text"]
        out[concept["canonical_record_id"]] = canonical
        tokens = reversible_tokens(canonical)
        for member in concept["members"]:
            out[member["record_id"]] = apply_script(tokens, member["ops"])
    for single in payload["singletons"]:
        out[single["record_id"]] = single["text"]
    return out
