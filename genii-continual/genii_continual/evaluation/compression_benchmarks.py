"""Compression benchmarks: reproducible measurements of every compression method on given tables, and the cycle's
compression summary from the stored results.

The benchmark reports, per method: ratio, storage reduction, whether it is lossless (verified by round trip),
reconstruction error, semantic retention, retrieval accuracy and downstream retention where they apply, and the
time taken. The selected representation is the smallest one whose retention passes the threshold — "smaller" alone
never decides.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np
import pyarrow as pa
from sqlalchemy import select

from ..compression.lossless_compression import compress_table_lossless
from ..compression.statistical_compression import statistical_compress
from ..infrastructure.database import CompressionResultRow, Database


def benchmark_table(table: pa.Table, schema: Any = None, text_column: str | None = None,
                    embedder: Any = None, codecs: list[str] | None = None, level: int = 19) -> dict[str, Any]:
    out: dict[str, Any] = {"rows": table.num_rows, "columns": table.num_columns, "methods": []}
    started = time.time()
    for r in compress_table_lossless(table, codecs or ["zstd", "lz4", "brotli"], level):
        out["methods"].append({"method": r.method, "lossless": True, "verified": r.verified, "ratio": r.ratio,
                               "bytes": r.compressed_bytes, "original_bytes": r.original_bytes,
                               "seconds": r.seconds})
    if schema is not None and schema.numeric_fields():
        st = statistical_compress(table, schema)
        if st is not None:
            out["methods"].append({"method": "statistical", "lossless": False, "ratio": st.ratio,
                                   "reconstruction_error": st.reconstruction_error,
                                   "components": st.pca.get("components"),
                                   "intrinsic_dimension": st.intrinsic_dimension})
    if text_column and embedder is not None:
        from ..compression.semantic_compression import semantic_compress

        texts = [t or "" for t in table.column(text_column).to_pylist()]
        ids = [str(i) for i in range(len(texts))]
        sem = semantic_compress(ids, texts, embedder)
        out["methods"].append({"method": "semantic", "lossless": sem.lossless_verified, "ratio": sem.ratio,
                               "semantic_retention": sem.semantic_retention,
                               "retrieval_accuracy": sem.retrieval_accuracy, "concepts": len(sem.concepts)})
    out["seconds"] = time.time() - started
    return out


def cycle_summary(db: Database, cycle_id: str) -> dict[str, Any]:
    with db.session() as s:
        rows = list(s.execute(select(CompressionResultRow).where(CompressionResultRow.cycle_id == cycle_id)).scalars())
    if not rows:
        return {"results": 0}
    by_method: dict[str, list[CompressionResultRow]] = {}
    for r in rows:
        by_method.setdefault(r.method, []).append(r)
    methods = {}
    for method, rs in by_method.items():
        orig = sum(r.original_bytes for r in rs)
        comp = sum(r.compressed_bytes for r in rs)

        def mean(attr: str, rs: list[CompressionResultRow] = rs) -> float | None:
            values = [getattr(r, attr) for r in rs if getattr(r, attr) is not None]
            return float(np.mean(values)) if values else None

        methods[method] = {"versions": len(rs), "original_bytes": orig, "compressed_bytes": comp,
                           "ratio": orig / comp if comp else None, "lossless": all(r.lossless for r in rs),
                           "reconstruction_error": mean("reconstruction_error"),
                           "semantic_retention": mean("semantic_retention"),
                           "retrieval_accuracy": mean("retrieval_accuracy"), "downstream": mean("downstream_score"),
                           "seconds": float(sum(r.seconds for r in rs))}
    selected = [r for r in rows if (r.details_json or {}).get("selected")]
    orig = sum(r.original_bytes for r in selected)
    comp = sum(r.compressed_bytes for r in selected)
    return {"results": len(rows), "methods": methods,
            "selected": {"versions": len(selected), "original_bytes": orig, "compressed_bytes": comp,
                         "ratio": orig / comp if comp else None,
                         "storage_reduction": 1 - comp / orig if orig else None}}
