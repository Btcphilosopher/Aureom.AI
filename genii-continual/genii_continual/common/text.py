"""Text normalisation, tokenisation and string similarity shared by every subsystem."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable, Iterator

WORD_RE = re.compile(r"[A-Za-z\u00C0-\u024F\u0370-\u03FF][A-Za-z0-9\u00C0-\u024F\u0370-\u03FF'_\-]*|\d+(?:[.,]\d+)*(?:[eE][-+]?\d+)?|°[CFK]?|%")
SENTENCE_RE = re.compile(r"(?<=[.!?;])\s+(?=[A-Z0-9\"'(\[])")
NUMBER_RE = re.compile(r"[-+]?\d+(?:,\d{3})*(?:\.\d+)?(?:[eE][-+]?\d+)?")

STOPWORDS = frozenset(
    ["a", "an", "the", "and", "or", "but", "if", "then", "else", "of", "at", "by", "for", "with", "about", "against", "between", "into", "through", "during", "before", "after", "above", "below", "to", "from", "up", "down", "in", "out", "on", "off", "over", "under", "again", "further", "once", "here", "there", "when", "where", "why", "how", "all", "any", "both", "each", "few", "more", "most", "other", "some", "such", "no", "nor", "not", "only", "own", "same", "so", "than", "too", "very", "can", "will", "just", "should", "now", "is", "are", "was", "were", "be", "been", "being", "have", "has", "had", "having", "do", "does", "did", "doing", "this", "that", "these", "those", "it", "its", "they", "them", "their", "which", "who", "whom", "what", "as", "also", "may", "might", "must", "shall", "would", "could", "our", "we", "you", "your", "he", "she", "his", "her", "i", "me", "my"]
)

_IRREGULAR_PLURALS = {
    "phenomena": "phenomenon",
    "criteria": "criterion",
    "data": "data",
    "analyses": "analysis",
    "hypotheses": "hypothesis",
    "theses": "thesis",
    "matrices": "matrix",
    "vertices": "vertex",
    "indices": "index",
    "children": "child",
    "people": "person",
    "men": "man",
    "women": "woman",
    "feet": "foot",
    "teeth": "tooth",
    "mice": "mouse",
    "geese": "goose",
}


def normalise_unicode(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))


def tokenize(text: str, lower: bool = True) -> list[str]:
    text = normalise_unicode(text)
    tokens = WORD_RE.findall(text)
    return [t.lower() for t in tokens] if lower else tokens


def content_tokens(text: str) -> list[str]:
    return [t for t in tokenize(text) if t not in STOPWORDS and len(t) > 1]


def sentences(text: str) -> list[str]:
    text = re.sub(r"\s+", " ", normalise_unicode(text)).strip()
    if not text:
        return []
    return [s.strip() for s in SENTENCE_RE.split(text) if s.strip()]


def singularise(word: str) -> str:
    w = word.lower()
    if w in _IRREGULAR_PLURALS:
        return _IRREGULAR_PLURALS[w]
    if len(w) <= 3 or w.endswith(("ss", "us", "is", "ics")):
        return w
    if w.endswith("ies") and len(w) > 4:
        return w[:-3] + "y"
    if w.endswith(("ches", "shes", "xes", "zes", "sses")):
        return w[:-2]
    if w.endswith("s"):
        return w[:-1]
    return w


def normalise_name(name: str) -> str:
    """Canonical key for an entity name: case, accents, punctuation, articles and plurals folded."""
    text = strip_accents(normalise_unicode(name)).lower()
    text = re.sub(r"[_\-/]+", " ", text)
    text = re.sub(r"[^\w\s.]", " ", text)
    words = [w for w in text.split() if w not in {"the", "a", "an"}]
    return " ".join(singularise(w) for w in words).strip()


def char_ngrams(text: str, n: int = 3) -> list[str]:
    padded = f" {text} "
    return [padded[i:i + n] for i in range(max(1, len(padded) - n + 1))]


def word_ngrams(tokens: list[str], n: int) -> Iterator[str]:
    for i in range(len(tokens) - n + 1):
        yield " ".join(tokens[i:i + n])


def shingles(text: str, size: int = 5) -> set[str]:
    """Character shingles of whitespace-normalised lower-case text, used by MinHash."""
    clean = re.sub(r"\s+", " ", normalise_unicode(text).lower()).strip()
    if len(clean) <= size:
        return {clean} if clean else set()
    return {clean[i:i + size] for i in range(len(clean) - size + 1)}


def jaccard(a: Iterable[str], b: Iterable[str]) -> float:
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    return len(sa & sb) / max(1, len(sa | sb))


def jaro_winkler(a: str, b: str, prefix_scale: float = 0.1) -> float:
    """Jaro-Winkler similarity in [0, 1]."""
    if a == b:
        return 1.0
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    window = max(0, max(la, lb) // 2 - 1)
    match_a = [False] * la
    match_b = [False] * lb
    matches = 0
    for i, ch in enumerate(a):
        lo, hi = max(0, i - window), min(lb, i + window + 1)
        for j in range(lo, hi):
            if not match_b[j] and b[j] == ch:
                match_a[i] = match_b[j] = True
                matches += 1
                break
    if not matches:
        return 0.0
    transpositions = 0
    j = 0
    for i in range(la):
        if match_a[i]:
            while not match_b[j]:
                j += 1
            if a[i] != b[j]:
                transpositions += 1
            j += 1
    m = float(matches)
    jaro = (m / la + m / lb + (m - transpositions / 2) / m) / 3
    prefix = 0
    for ca, cb in zip(a[:4], b[:4]):
        if ca != cb:
            break
        prefix += 1
    return jaro + prefix * prefix_scale * (1 - jaro)


def parse_number(text: str) -> float | None:
    match = NUMBER_RE.search(text)
    if not match:
        return None
    try:
        return float(match.group(0).replace(",", ""))
    except ValueError:
        return None


def chunk_text(text: str, target_chars: int) -> list[str]:
    """Split a document into passages of about target_chars, on sentence boundaries."""
    parts: list[str] = []
    current: list[str] = []
    size = 0
    for paragraph in re.split(r"\n\s*\n", text):
        for sentence in sentences(paragraph):
            if size + len(sentence) > target_chars and current:
                parts.append(" ".join(current))
                current, size = [], 0
            current.append(sentence)
            size += len(sentence) + 1
        if size > target_chars * 0.6 and current:
            parts.append(" ".join(current))
            current, size = [], 0
    if current:
        parts.append(" ".join(current))
    return [p for p in parts if p.strip()]
