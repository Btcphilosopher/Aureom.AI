"""Compression: every lossless path is exact; lossy methods are evaluated, never assumed better for being smaller."""

from __future__ import annotations

from typing import Any

import numpy as np
import pyarrow as pa
import pytest
from sqlalchemy import select

from genii_continual.common.native import (
    cdc_chunks,
    delta_zigzag_decode,
    delta_zigzag_encode,
)
from genii_continual.compression.compression_metrics import (
    CompressionEvaluation,
    select_representation,
)
from genii_continual.compression.lossless_compression import (
    benchmark_codecs,
    columnar_decode,
    columnar_encode,
    compress_bytes,
    decompress_bytes,
    parquet_bytes,
    read_parquet_bytes,
    train_dictionary,
)
from genii_continual.compression.semantic_compression import (
    reconstruct,
    semantic_compress,
)
from genii_continual.compression.statistical_compression import statistical_compress
from genii_continual.infrastructure.database import CompressionResultRow
from genii_continual.infrastructure.embedding_models import HashingEmbedder
from genii_continual.ingestion.schema_detector import detect_schema
from genii_continual.memory.raw_memory import RawArchive


def _table(n: int = 400, seed: int = 3) -> pa.Table:
    rng = np.random.default_rng(seed)
    t = np.arange(n)
    return pa.table({"ts": t, "temp_c": 20 + np.sin(t / 15) + rng.normal(0, 0.05, n),
                     "pressure_kpa": 101 + 0.5 * np.sin(t / 15) + rng.normal(0, 0.02, n),
                     "site": rng.choice(["north", "south", "east"], n).tolist(),
                     "note": [None if i % 7 else f"inspection {i}" for i in range(n)]})


@pytest.mark.parametrize("codec", ["zstd", "lz4", "brotli"])
def test_codecs_roundtrip(codec: str) -> None:
    data = b"GENII continual " * 500 + bytes(range(256))
    assert decompress_bytes(compress_bytes(data, codec), codec) == data


def test_dictionary_compression_roundtrip() -> None:
    samples = [f'{{"sensor": "s{i % 5}", "value": {i * 0.37:.3f}, "unit": "kPa"}}'.encode() for i in range(400)]
    dictionary = train_dictionary(samples, 2048)
    assert dictionary
    for s in samples[:20]:
        assert decompress_bytes(compress_bytes(s, "zstd", dictionary=dictionary), "zstd", dictionary=dictionary) == s


def test_columnar_and_parquet_are_lossless() -> None:
    table = _table()
    data, encodings = columnar_encode(table)
    assert columnar_decode(data).equals(table)
    assert set(encodings) == set(table.column_names)
    assert read_parquet_bytes(parquet_bytes(table)).equals(table)


def test_delta_zigzag_and_cdc() -> None:
    values = np.cumsum(np.random.default_rng(1).integers(-5, 6, 1000)).astype(np.int64)
    assert np.array_equal(delta_zigzag_decode(delta_zigzag_encode(values)), values)
    data = np.random.default_rng(2).integers(0, 256, 200_000, dtype=np.uint8).tobytes()
    chunks = cdc_chunks(data)
    assert b"".join(data[c.offset:c.offset + c.length] for c in chunks) == data
    # content-defined boundaries survive an insertion near the start
    shifted = cdc_chunks(b"xyz" + data)
    assert len({c.sha256 for c in chunks} & {c.sha256 for c in shifted}) >= len(chunks) - 3


def test_raw_archive_deduplicates_and_restores(tmp_path: Any) -> None:
    from genii_continual.infrastructure.object_store import LocalObjectStore

    store = LocalObjectStore(tmp_path)
    archive = RawArchive(store)
    data = np.random.default_rng(5).integers(0, 256, 100_000, dtype=np.uint8).tobytes()
    a = archive.store_bytes(data)
    b = archive.store_bytes(data[:60_000] + b"changed" + data[60_000:])
    assert archive.restore(a.manifest_key) == data
    assert b.new_chunks < b.chunks and b.stored_bytes_added < a.stored_bytes_added / 2  # unchanged chunks are shared


def test_semantic_compression_reconstructs_exactly() -> None:
    texts = [f"The melting point of sample {i % 4} was measured at {300 + i} K in the furnace." for i in range(40)]
    texts += ["Completely different sentence about orbital mechanics and gravity."]
    ids = [f"r{i}" for i in range(len(texts))]
    result = semantic_compress(ids, texts, HashingEmbedder(256), threshold=0.6)
    payload = result.to_payload(dict(zip(ids, texts)))
    assert reconstruct(payload) == dict(zip(ids, texts))
    assert result.concepts and result.ratio > 1.0


def test_statistical_compression_reports_error() -> None:
    table = _table()
    result = statistical_compress(table, detect_schema(table))
    d = result.to_dict()
    assert d["reconstruction_error"] is not None and d["reconstruction_error"] < 0.5
    assert result.ratio > 1.0


def test_selection_prefers_retention_over_size() -> None:
    small_but_lossy = CompressionEvaluation("tiny", False, 1000, 10, reconstruction_error=0.6, semantic_retention=0.4,
                                            retrieval_accuracy=0.5, downstream_score=0.5)
    exact = CompressionEvaluation("zstd", True, 1000, 300, reconstruction_error=0.0, semantic_retention=1.0,
                                  retrieval_accuracy=1.0, downstream_score=1.0)
    choice = select_representation([small_but_lossy, exact], min_retention=0.9)
    assert choice["chosen"] == "zstd"


def test_codec_benchmark_measures_speed_and_ratio() -> None:
    results = benchmark_codecs(b"abc" * 10000, ["zstd", "lz4"])
    assert all(r.ratio > 1 and r.compress_mb_s > 0 for r in results)


def test_compression_stage_results(synthesised: dict[str, Any]) -> None:
    rt = synthesised["rt"]
    with rt.db.session() as s:
        rows = list(s.execute(select(CompressionResultRow)).scalars())
    methods = {r.method for r in rows}
    assert {"csv+zstd", "genii_columnar", "semantic", "statistical"} <= methods
    from genii_continual.infrastructure.database import StageRunRow

    with rt.db.session() as s:
        run = s.execute(select(StageRunRow).where(StageRunRow.stage == "compression")).scalars().first()
    per_version = run.result_json["per_version"]
    chosen = {v["selection"]["chosen"] for v in per_version.values() if v.get("selection")}
    assert chosen and chosen <= methods
    for r in rows:
        if r.lossless:
            assert r.reconstruction_error in (0.0, None)
    # every version keeps a lossless representation, whatever was selected
    versions = {r.version_id for r in rows}
    assert versions == {r.version_id for r in rows if r.lossless}
