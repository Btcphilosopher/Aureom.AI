"""Compression benchmark over every sample dataset: lossless codecs and layouts (exactness verified), statistical,
semantic and neural compression with their quality measures, plus native-versus-Python speed of the core kernels.
Smaller is never reported as better on its own: each lossy method is listed with the fidelity it keeps.

    python benchmarks/compression_benchmark.py --workspace /tmp/bench
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path
from typing import Any

import numpy as np

from common import prepare, runtime


def kernel_speed() -> dict[str, Any]:
    from genii_continual.common import native

    data = np.random.default_rng(0).integers(0, 256, 8_000_000, dtype=np.uint8).tobytes()
    texts = [f"sample sentence number {i} about thermal conductivity of copper and alloys" for i in range(4000)]
    out: dict[str, Any] = {"native_available": native.native_info().get("available", False)}

    def timed(fn: Any, *args: Any) -> float:
        start = time.perf_counter()
        fn(*args)
        return time.perf_counter() - start

    out["cdc_mb_s"] = len(data) / 1e6 / timed(native.cdc_chunks, data)
    out["minhash_texts_s"] = len(texts) / timed(native.minhash_signatures, texts)
    values = np.cumsum(np.random.default_rng(1).integers(-3, 4, 2_000_000)).astype(np.int64)
    out["delta_zigzag_mvalues_s"] = len(values) / 1e6 / timed(native.delta_zigzag_encode, values)
    if out["native_available"]:
        out["python_cdc_mb_s"] = len(data[:1_000_000]) / 1e6 / timed(native.py_cdc_chunks, data[:1_000_000])
        out["python_minhash_texts_s"] = 400 / timed(native.py_minhash_signatures, texts[:400])
    return out


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=str(Path(__file__).resolve().parent / "workspace"))
    ap.add_argument("--cycles", type=int, default=3)
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "results"))
    args = ap.parse_args()
    rt = runtime(Path(args.workspace))
    prepare(rt, args.cycles)
    from genii_continual.evaluation.compression_benchmarks import benchmark_table
    from genii_continual.ingestion.pipeline import current_versions
    from genii_continual.reporting.dataset_analytics import compression_by_method, totals

    rows = []
    for v in current_versions(rt.db, rt.store):
        table = v.table()
        if table.num_rows == 0:
            continue
        cfg = rt.settings.compression  # the engine's codecs and level, so the numbers are comparable
        res = benchmark_table(table, v.schema, v.schema.text_column, rt.embedder,
                              codecs=list(cfg.lossless_codecs), level=cfg.zstd_level)
        res.update(dataset=v.name, modality=v.modality)
        rows.append(res)
        best = max((m for m in res["methods"] if m["lossless"]), key=lambda m: m["ratio"])
        print(f"{v.name:28s} {table.num_rows:6d} rows  best lossless {best['method']:20s} {best['ratio']:.2f}x")
    engine = compression_by_method(rt.db)
    kernels = kernel_speed()
    summary = {"datasets": rows, "engine_results_by_method": engine, "totals": totals(rt.db), "kernels": kernels}
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "compression_benchmark.json").write_text(json.dumps(summary, indent=1, default=str))
    lines = ["# Compression benchmark", "", "## Per dataset (lossless results are verified byte-exact)", "",
             "| dataset | rows | method | lossless | ratio | quality |", "|---|---|---|---|---|---|"]
    for r in rows:
        for m in r["methods"]:
            quality = ("exact" if m.get("verified") else "") if m["lossless"] else \
                ", ".join(f"{k} {m[k]:.4f}" for k in ("reconstruction_error", "semantic_retention", "retrieval_accuracy")
                          if isinstance(m.get(k), float))
            lines.append(f"| {r['dataset']} | {r['rows']} | {m['method']} | {'yes' if m['lossless'] else 'no'} | "
                         f"{m['ratio']:.2f} | {quality} |")
    lines += ["", "## Engine results by method (all cycles)", "",
              "| method | versions | ratio | reconstruction error | semantic retention | retrieval | downstream |",
              "|---|---|---|---|---|---|---|"]
    for m in engine:
        def f(v: Any) -> str:
            return "—" if v is None else f"{v:.4f}"
        lines.append(f"| {m['method']} | {m['versions']} | {f(m['ratio'])} | {f(m['reconstruction_error'])} | "
                     f"{f(m['semantic_retention'])} | {f(m['retrieval_accuracy'])} | {f(m['downstream_score'])} |")
    t = summary["totals"]
    lines += ["", f"Totals: {t['dataset_bytes']:,} dataset bytes → {t['lossless_bytes']:,} lossless "
              f"({t['lossless_ratio']:.2f}×), {t['selected_representation_bytes']:,} in selected representations.", "",
              "## Kernels", "", "```", json.dumps(kernels, indent=1), "```"]
    (out / "compression_benchmark.md").write_text("\n".join(lines) + "\n")
    print("\n".join(lines[-8:]))


if __name__ == "__main__":
    main()
