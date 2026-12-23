# genii-core

The native backend of GENII-CONTINUAL. It provides the hot paths of ingestion and compression:

| function | what it does |
|---|---|
| `scan_files(paths, threads)` | parallel (rayon) SHA-256, size, kind (magic bytes, then extension) and line count |
| `cdc_chunks(data, min, avg, max)` | content-defined chunking (gear rolling hash) with per-chunk SHA-256, for deduplicating the raw archive across dataset versions |
| `minhash_signatures(texts, num_perm, shingle, seed)` | MinHash over character shingles, for near-duplicate detection |
| `delta_zigzag_encode` / `decode` | integer column codec used by the columnar compressor |
| `zstd_compress_many` / `zstd_decompress_many` | parallel Zstandard over independent blocks (standard frames) |
| `RecordIndex` | compact, persistable set of record ids for incremental ingestion |

Each kernel is **bit-identical** to its Python implementation in `genii_continual/common/native.py`. The engine produces the same chunks, signatures and duplicate groups with or without the extension. `genii_continual/tests/test_native.py` checks this on random inputs, and the full test suite passes on both backends (`GENII_CONTINUAL_NATIVE=0` forces Python).

## Build

```bash
pip install maturin
maturin develop --release
```

`maturin develop` installs `genii_core` into the active environment. Alternatively, build a wheel:

```bash
maturin build --release
```

Rust unit tests and the stand-alone scanner:

```bash
cargo test --release
cargo run --release --bin genii-scan -- --chunks /path/to/data
```

The scanner prints one JSON object per file.

The wheel uses the stable ABI (`abi3`, Python ≥ 3.11).
