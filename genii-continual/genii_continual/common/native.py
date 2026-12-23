"""Bridge to the Rust backend (``rust/genii-core``, imported as ``genii_core``).

Every function here has a Python implementation that gives bit-identical results, so the engine runs without the
compiled extension and the tests can check the two against each other. ``BACKEND`` says which one is active;
``GENII_CONTINUAL_NATIVE=0`` forces the Python versions.
"""

from __future__ import annotations

import hashlib
import mimetypes
import os
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

import numpy as np

try:  # pragma: no cover - depends on the build
    if os.environ.get("GENII_CONTINUAL_NATIVE", "1") == "0":
        raise ImportError("disabled by GENII_CONTINUAL_NATIVE=0")
    import genii_core as _native  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - depends on the build
    _native = None

BACKEND = "rust" if _native is not None else "python"
NATIVE_VERSION = getattr(_native, "__version__", None) if _native is not None else None

MERSENNE_31 = 2_147_483_647
_MASK64 = (1 << 64) - 1
GEAR_SEED = 0x67656E69692D6364  # "genii-cd"


# --------------------------------------------------------------------------------------------- primitives

def splitmix64(state: int) -> tuple[int, int]:
    """One SplitMix64 step: returns (new_state, output). Shared with the Rust backend."""
    state = (state + 0x9E3779B97F4A7C15) & _MASK64
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return state, z ^ (z >> 31)


def fnv1a32(data: bytes) -> int:
    h = 0x811C9DC5
    for byte in data:
        h ^= byte
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def _minhash_params(num_perm: int, seed: int) -> tuple[np.ndarray, np.ndarray]:
    state = seed & _MASK64
    a = np.empty(num_perm, dtype=np.uint64)
    b = np.empty(num_perm, dtype=np.uint64)
    for i in range(num_perm):
        state, x = splitmix64(state)
        a[i] = (x % (MERSENNE_31 - 1)) + 1
        state, y = splitmix64(state)
        b[i] = y % MERSENNE_31
    return a, b


_GEAR: np.ndarray | None = None


def gear_table() -> np.ndarray:
    global _GEAR
    if _GEAR is None:
        state = GEAR_SEED
        values = []
        for _ in range(256):
            state, out = splitmix64(state)
            values.append(out)
        _GEAR = np.array(values, dtype=np.uint64)
    return _GEAR


# --------------------------------------------------------------------------------------------- MinHash

def minhash_signatures(normalised_texts: list[str], num_perm: int = 128, shingle: int = 5, seed: int = 7) -> np.ndarray:
    """MinHash signatures (uint32 matrix, one row per text) over character shingles.

    Texts must already be normalised (``common.text.shingles`` rules: NFKC, lower case, single spaces); both
    backends shingle by Unicode code point.
    """
    if _native is not None and hasattr(_native, "minhash_signatures"):
        out = _native.minhash_signatures(list(normalised_texts), num_perm, shingle, seed)
        return np.asarray(out, dtype=np.uint32).reshape(len(normalised_texts), num_perm)
    return _minhash_python(normalised_texts, num_perm, shingle, seed)


def _minhash_python(texts: list[str], num_perm: int, shingle: int, seed: int) -> np.ndarray:
    a, b = _minhash_params(num_perm, seed)
    out = np.full((len(texts), num_perm), MERSENNE_31, dtype=np.uint64)
    for row, text in enumerate(texts):
        if not text:
            continue
        if len(text) <= shingle:
            grams = {text}
        else:
            grams = {text[i:i + shingle] for i in range(len(text) - shingle + 1)}
        xs = np.fromiter((fnv1a32(g.encode("utf-8")) for g in grams), dtype=np.uint64, count=len(grams))
        hashed = (xs[:, None] * a[None, :] + b[None, :]) % np.uint64(MERSENNE_31)
        out[row] = hashed.min(axis=0)
    return out.astype(np.uint32)


def minhash_jaccard(sig_a: np.ndarray, sig_b: np.ndarray) -> float:
    return float(np.mean(sig_a == sig_b))


# --------------------------------------------------------------------------------------------- chunking

@dataclass(frozen=True)
class Chunk:
    offset: int
    length: int
    sha256: str


def cdc_chunks(data: bytes, min_size: int = 2048, avg_size: int = 8192, max_size: int = 65536) -> list[Chunk]:
    """Content-defined chunks (gear rolling hash). Inserting bytes only changes the chunks around the insertion,
    so successive versions of a file share most chunks and the archive stores them once."""
    if _native is not None and hasattr(_native, "cdc_chunks"):
        return [Chunk(o, n, h) for o, n, h in _native.cdc_chunks(bytes(data), min_size, avg_size, max_size)]
    return _cdc_python(data, min_size, avg_size, max_size)


def _cdc_mask(avg_size: int) -> int:
    bits = max(1, int(round(np.log2(max(2, avg_size)))))
    return (((1 << bits) - 1) << (64 - bits)) & _MASK64


def rolling_gear_hash(data: bytes) -> np.ndarray:
    n = len(data)
    if n == 0:
        return np.zeros(0, dtype=np.uint64)
    g = gear_table()[np.frombuffer(data, dtype=np.uint8)]
    h = np.zeros(n, dtype=np.uint64)
    with np.errstate(over="ignore"):
        for k in range(min(64, n)):
            h[k:] += g[: n - k] << np.uint64(k)
    return h


def _cdc_python(data: bytes, min_size: int, avg_size: int, max_size: int) -> list[Chunk]:
    n = len(data)
    if n == 0:
        return []
    mask = np.uint64(_cdc_mask(avg_size))
    candidates = np.flatnonzero((rolling_gear_hash(data) & mask) == 0)
    chunks: list[Chunk] = []
    start = 0
    while start < n:
        if n - start <= min_size:
            end = n
        else:
            idx = np.searchsorted(candidates, start + min_size - 1)
            end = min(n, start + max_size)
            if idx < len(candidates) and candidates[idx] + 1 <= end:
                end = int(candidates[idx]) + 1
        piece = data[start:end]
        chunks.append(Chunk(start, end - start, hashlib.sha256(piece).hexdigest()))
        start = end
    return chunks


# --------------------------------------------------------------------------------------------- file scanning

@dataclass(frozen=True)
class FileScan:
    path: str
    size: int
    sha256: str
    kind: str
    lines: int


_MAGIC = [
    (b"%PDF", "pdf"),
    (b"PAR1", "parquet"),
    (b"\x89HDF\r\n\x1a\n", "hdf5"),
    (b"\x89PNG", "image"),
    (b"\xff\xd8\xff", "image"),
    (b"GIF8", "image"),
    (b"RIFF", "riff"),
    (b"SQLite format 3\x00", "sqlite"),
    (b"\x93NUMPY", "npy"),
    (b"\x1aE\xdf\xa3", "video"),
    (b"ID3", "audio"),
    (b"fLaC", "audio"),
    (b"OggS", "audio"),
]

_EXTENSION_KIND = {
    ".csv": "csv", ".tsv": "csv", ".json": "json", ".jsonl": "jsonl", ".ndjson": "jsonl", ".parquet": "parquet",
    ".xml": "xml", ".txt": "txt", ".md": "txt", ".rst": "txt", ".pdf": "pdf", ".docx": "docx", ".xlsx": "xlsx",
    ".xlsm": "xlsx", ".db": "sqlite", ".sqlite": "sqlite", ".sqlite3": "sqlite", ".h5": "hdf5", ".hdf5": "hdf5",
    ".nc": "hdf5", ".npy": "npy", ".npz": "npz", ".png": "image", ".jpg": "image", ".jpeg": "image", ".gif": "image",
    ".bmp": "image", ".tif": "image", ".tiff": "image", ".webp": "image", ".wav": "audio", ".mp3": "audio",
    ".flac": "audio", ".ogg": "audio", ".m4a": "audio", ".mp4": "video", ".webm": "video", ".mkv": "video",
    ".mov": "video", ".avi": "video", ".fvecs": "vectors", ".faiss": "vectors", ".zip": "zip",
}


def detect_kind(path: str, head: bytes) -> str:
    ext = Path(path).suffix.lower()
    if ext in {".docx", ".xlsx", ".xlsm", ".npz"}:
        return _EXTENSION_KIND[ext]
    for magic, kind in _MAGIC:
        if head.startswith(magic):
            if kind == "riff":
                return "audio" if head[8:12] == b"WAVE" else "video" if head[8:12] == b"AVI " else "binary"
            return kind
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "video"
    if ext in _EXTENSION_KIND:
        return _EXTENSION_KIND[ext]
    guessed, _ = mimetypes.guess_type(path)
    if guessed and guessed.startswith("text/"):
        return "txt"
    return "binary"


def _scan_one(path: str) -> FileScan:
    digest = hashlib.sha256()
    size = 0
    lines = 0
    head = b""
    with open(path, "rb") as handle:
        while chunk := handle.read(1 << 20):
            if not head:
                head = chunk[:64]
            digest.update(chunk)
            size += len(chunk)
            lines += chunk.count(b"\n")
    kind = detect_kind(path, head)
    return FileScan(path=path, size=size, sha256=digest.hexdigest(), kind=kind, lines=lines)


def scan_files(paths: list[str], threads: int = 0) -> list[FileScan]:
    """Size, SHA-256, kind and line count of many files in parallel (rayon in Rust, threads in Python)."""
    if not paths:
        return []
    if _native is not None and hasattr(_native, "scan_files"):
        return [FileScan(*row) for row in _native.scan_files(list(paths), threads)]
    workers = threads or min(32, (os.cpu_count() or 2))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        return list(pool.map(_scan_one, paths))


# --------------------------------------------------------------------------------------------- numeric codecs

def delta_zigzag_encode(values: np.ndarray) -> np.ndarray:
    """Delta then zig-zag encode an int64 array: small differences become small unsigned numbers."""
    v = np.asarray(values, dtype=np.int64)
    if _native is not None and hasattr(_native, "delta_zigzag_encode"):
        return np.frombuffer(_native.delta_zigzag_encode(v.tobytes()), dtype=np.uint64).copy()
    if v.size == 0:
        return np.zeros(0, dtype=np.uint64)
    with np.errstate(over="ignore"):
        d = np.empty_like(v)
        d[0] = v[0]
        d[1:] = v[1:] - v[:-1]
        return ((d << np.int64(1)) ^ (d >> np.int64(63))).astype(np.uint64)


def delta_zigzag_decode(encoded: np.ndarray) -> np.ndarray:
    u = np.asarray(encoded, dtype=np.uint64)
    if _native is not None and hasattr(_native, "delta_zigzag_decode"):
        return np.frombuffer(_native.delta_zigzag_decode(u.tobytes()), dtype=np.int64).copy()
    if u.size == 0:
        return np.zeros(0, dtype=np.int64)
    with np.errstate(over="ignore"):
        d = (u >> np.uint64(1)).astype(np.int64) ^ -(u & np.uint64(1)).astype(np.int64)
        return np.cumsum(d, dtype=np.int64)


def zstd_compress_many(blocks: list[bytes], level: int = 19) -> list[bytes]:
    """Compress independent blocks with Zstandard: in parallel in Rust, sequentially in Python. Both produce
    standard zstd frames that either side decompresses."""
    level = max(1, min(level, 22))
    if _native is not None and hasattr(_native, "zstd_compress_many") and len(blocks) > 1:
        return list(_native.zstd_compress_many([bytes(b) for b in blocks], level))
    import zstandard

    compressor = zstandard.ZstdCompressor(level=level)
    return [compressor.compress(b) for b in blocks]


# --------------------------------------------------------------------------------------------- record index

class RecordIndex:
    """Set of record ids (hex digests) for incremental ingestion. The Rust version keeps 128-bit keys in a compact
    hash set and persists them; the Python version keeps strings."""

    def __init__(self) -> None:
        self._native = _native.RecordIndex() if _native is not None and hasattr(_native, "RecordIndex") else None
        self._ids: set[str] = set()

    def __len__(self) -> int:
        return len(self._native) if self._native is not None else len(self._ids)

    def add_many(self, ids: list[str]) -> list[bool]:
        """Add ids; returns, for each, whether it was new."""
        if self._native is not None:
            return list(self._native.add_many(list(ids)))
        flags = []
        for rid in ids:
            new = rid not in self._ids
            if new:
                self._ids.add(rid)
            flags.append(new)
        return flags

    def contains_many(self, ids: list[str]) -> list[bool]:
        if self._native is not None:
            return list(self._native.contains_many(list(ids)))
        return [rid in self._ids for rid in ids]


def native_info() -> dict[str, str | bool | None]:
    return {"backend": BACKEND, "version": NATIVE_VERSION, "available": _native is not None}


def py_cdc_chunks(data: bytes, min_size: int = 2048, avg_size: int = 8192, max_size: int = 65536) -> list[Chunk]:
    """The Python implementation, whatever backend is active (benchmarks and parity tests)."""
    return _cdc_python(data, min_size, avg_size, max_size)


def py_minhash_signatures(texts: list[str], num_perm: int = 128, shingle: int = 5, seed: int = 7) -> np.ndarray:
    return _minhash_python(texts, num_perm, shingle, seed)
