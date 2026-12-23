"""The Rust backend (``genii_core``) must give bit-identical results to the Python implementations, so the engine
produces the same chunks, record ids and duplicate groups whichever backend is installed. Skipped when the extension
is not built (``maturin develop --release`` in rust/genii-core)."""

from __future__ import annotations

import random
from pathlib import Path

import numpy as np
import pytest

from genii_continual.common import native

genii_core = pytest.importorskip("genii_core")


def _random_bytes(n: int, seed: int) -> bytes:
    rng = np.random.default_rng(seed)
    # mix of random and repetitive content so that boundaries occur at both small and maximum sizes
    parts = [rng.integers(0, 256, n // 2, dtype=np.uint8).tobytes(), b"repeat-block " * (n // 26)]
    return b"".join(parts)


@pytest.mark.parametrize("sizes", [(2048, 8192, 65536), (64, 256, 1024), (16, 64, 128)])
def test_cdc_parity(sizes: tuple[int, int, int]) -> None:
    for seed, n in [(1, 0), (2, 10), (3, 5000), (4, 400_000)]:
        data = _random_bytes(n, seed)
        py = native._cdc_python(data, *sizes)
        rs = [native.Chunk(o, n_, h) for o, n_, h in genii_core.cdc_chunks(data, *sizes)]
        assert py == rs


def test_minhash_parity() -> None:
    rng = random.Random(5)
    alphabet = "abcdefghij klmnöpqrstü 0123456789 ∑µ°"
    texts = ["", "a", "short", "exactly five"[:5]] + [
        "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 300))) for _ in range(200)]
    for num_perm, shingle, seed in [(128, 5, 7), (64, 3, 99), (16, 1, 0)]:
        py = native._minhash_python(texts, num_perm, shingle, seed)
        rs = np.asarray(genii_core.minhash_signatures(texts, num_perm, shingle, seed), dtype=np.uint32)
        assert np.array_equal(py, rs.reshape(len(texts), num_perm))


def test_delta_zigzag_parity() -> None:
    rng = np.random.default_rng(3)
    values = np.concatenate([rng.integers(-2**62, 2**62, 1000), np.cumsum(rng.integers(-5, 6, 5000)),
                             np.array([np.iinfo(np.int64).max, np.iinfo(np.int64).min, 0, -1])]).astype(np.int64)
    rs = np.frombuffer(genii_core.delta_zigzag_encode(values.tobytes()), dtype=np.uint64)
    with np.errstate(over="ignore"):
        d = np.empty_like(values)
        d[0] = values[0]
        d[1:] = values[1:] - values[:-1]
        py = ((d << np.int64(1)) ^ (d >> np.int64(63))).astype(np.uint64)
    assert np.array_equal(py, rs)
    back = np.frombuffer(genii_core.delta_zigzag_decode(rs.tobytes()), dtype=np.int64)
    assert np.array_equal(back, values)


def test_scan_parity(tmp_path: Path) -> None:
    files = {"a.csv": b"x,y\n1,2\n3,4\n", "b.pdf": b"%PDF-1.4\nbody\n", "c.unknownext": b"\x00\x01\x02",
             "d.wav": b"RIFF\x00\x00\x00\x00WAVEfmt ", "e.json": b'{"k": 1}', "big.txt": b"line\n" * 300_000}
    paths = []
    for name, content in files.items():
        (tmp_path / name).write_bytes(content)
        paths.append(str(tmp_path / name))
    py = [native._scan_one(p) for p in paths]
    rs = [native.FileScan(*row) for row in genii_core.scan_files(paths, 2)]
    for a, b in zip(py, rs, strict=True):
        assert (a.size, a.sha256, a.lines) == (b.size, b.sha256, b.lines)
        assert a.kind == b.kind or (b.kind == "binary" and a.kind == "txt")  # Python adds a MIME-type fallback


def test_record_index_and_parallel_zstd() -> None:
    import zstandard

    idx = genii_core.RecordIndex()
    ids = [f"{i:024x}" for i in range(10_000)] + ["not-a-hex-id"]
    assert all(idx.add_many(ids)) and not any(idx.add_many(ids[:50]))
    restored = genii_core.RecordIndex.from_bytes(idx.to_bytes())
    assert len(restored) == len(ids) and all(restored.contains_many(ids))
    assert not any(restored.contains_many(["ffff" * 6]))
    blocks = [(f"block {i} " * 2000).encode() for i in range(8)]
    frames = genii_core.zstd_compress_many(blocks, 9)
    assert [zstandard.ZstdDecompressor().decompress(f) for f in frames] == blocks
    assert genii_core.zstd_decompress_many(frames, [len(b) for b in blocks]) == blocks


def test_bridge_uses_native_backend() -> None:
    if native.BACKEND != "rust":
        pytest.skip("Python backend forced with GENII_CONTINUAL_NATIVE=0")
    data = _random_bytes(100_000, 9)
    assert native.cdc_chunks(data) == native._cdc_python(data, 2048, 8192, 65536)
