# GENII-CONTINUAL

Continuous data compression, knowledge synthesis and relearning engine for the GENII LLM platform (AUREOM.AI).

Every 24 hours the engine ingests new data, compresses it, extracts and reconciles knowledge, trains the model on what is new, relearns what it is forgetting, generates and quality-checks synthetic data, evaluates the result against frozen benchmarks and consolidates memory. A candidate model reaches production only if it passes independent validation, and the whole process is recorded so any model's learning history can be reconstructed.

| Layer | Language | Where |
|---|---|---|
| Engine, pipeline, learning, API | Python 3.11+ (PyTorch) | [`genii_continual/`](genii_continual/README.md) |
| Native backend: parallel scanning, chunking, MinHash, codecs | Rust (PyO3) | [`rust/genii-core/`](rust/genii-core/README.md) |
| Statistics engine: distribution tests, Bayesian retention, learning curves | R | [`r/genii_stats.R`](r/genii_stats.R) |
| Desktop dashboard | Kotlin (Compose Desktop) | [`dashboard/`](dashboard/README.md) |
| Mathematics of the engine | — | [`docs/MATHEMATICS.md`](docs/MATHEMATICS.md) |

---

## Install

Requirements: Python ≥ 3.11. Optional extras:
- R ≥ 4.1, for the statistics engine (the Python implementation is used when R is missing);
- Rust ≥ 1.75 with `maturin`, for the native backend (Python implementations with identical results are used otherwise);
- JDK 21 and Gradle ≥ 8.10, for the dashboard;
- PostgreSQL ≥ 14, for production (SQLite is the default).

```bash
cd genii-continual
pip install -e .                       # or: pip install -r genii_continual/requirements.txt
```

The native backend is optional and gives the same results:

```bash
cd rust/genii-core && maturin develop --release && cd ../..
```

```bash
genii-continual init                   # creates the workspace and database and checks the toolchain
```

`init` reports which backends are active: database, object store, statistics engine (R or Python) and native kernels (Rust or Python).

## Run the automated 24-hour experiment

```bash
genii-continual --workspace /tmp/genii experiment --cycles 3 --mode accelerated --time-scale 288
```

The experiment generates sample datasets in ten formats across seven domains (`samples/generate_samples.py`), delivered as three successive daily arrivals. It then runs three full 24-hour cycles on an accelerated clock (×288: one simulated day in five minutes). Each cycle runs all eight stages within its dynamically planned windows.

Output:
- `experiment_summary.md` in the workspace, with per-cycle metrics, the model lineage, checkpoint verification and the audit chain;
- the daily reports in `reports/cycle_NNNN/report.{md,json,html}`.

Example run (CPU, 4 cores, the default 546k-parameter specialist model):

| cycle | new records | KG nodes/edges | contested | I retention | G holdout | R retrieval | E bench | F forgetting | J | decision |
|---|---|---|---|---|---|---|---|---|---|---|
| 1 | 1630 | 161/100 | 0 | 0.576 | 0.531 | 0.990 | 0.583 | 0.000 | 2.181 | production |
| 2 | 1187 | 179/126 | 2 | 0.585 | 0.624 | 0.995 | 0.681 | 0.007 | 2.370 | production |
| 3 | 458 | 235/177 | 2 | 0.655 | 0.543 | 0.980 | 0.598 | 0.004 | 2.277 | rejected |

The cycle-3 candidate had a higher objective (J = 2.41 against production's 2.28) but was **rejected**. It had lost 0.061 on an earlier materials task, a significant drop (p = 0.007) above the 0.03 regression limit. Production stayed on the cycle-2 model, and the cycle-3 report lists the degraded task as a relearning priority, which the next cycle's relearning stage uses.

## Run continuously

```bash
genii-continual run                                   # real time: stages follow the wall clock (config: cycle.stages)
genii-continual run --mode accelerated --time-scale 1440
genii-continual run --mode continuous                 # cycles back to back; windows act as relative budgets
```

The scheduler:
- plans each cycle from the configured windows, re-planned from measured throughput and the pending workload (`cycle.dynamic_allocation`);
- gives time a stage leaves unused to the stages after it;
- resumes an interrupted stage from its completed work units;
- records a failed stage without stopping the cycle.

From any other process, `genii-continual pause` and `genii-continual resume` act through the database.

Data sources (`sources:` in the config):
- a directory inbox;
- a growing JSON-lines stream, tracked by offset;
- HTTP APIs with cursor pagination;
- SQL tables with an incremental column;
- a Qdrant collection.

Drop files into `<workspace>/inbox/` and the next ingestion stage versions them.

## Operate

```bash
genii-continual status                         # cycle, stage, production model, candidates awaiting approval
genii-continual report --cycle 3               # the daily report (markdown | json | html)
genii-continual history --version mv_…         # reconstructed learning history: parents, tasks, data, checkpoints
genii-continual search "thermal conductivity of copper" --kind fact
genii-continual approve mv_…  |  reject mv_…  |  rollback mv_…
genii-continual verify                         # audit hash chain, checkpoint hashes, archive integrity
genii-continual serve                          # telemetry and control API on 127.0.0.1:8470
```

The dashboard reads the API:

```bash
cd dashboard && gradle run
```

See [dashboard/README.md](dashboard/README.md).

### API

Read endpoints:

| endpoint | content |
|---|---|
| `GET /api/status` | engine, cycle progress and timeline, headline metrics, production model |
| `/api/cycles`, `/api/cycles/{n}` | cycles and their stage runs |
| `/api/datasets`, `/api/datasets/{id}` | datasets, versions, validation, schema, origin |
| `/api/compression` | results by method, with fidelity measures |
| `/api/knowledge`, `/api/knowledge/graph`, `/api/knowledge/node/{id}` | KG statistics, hypotheses, graph, node with provenance and version history |
| `/api/learning` | tasks, accuracy matrix, lineage, strategies, promotion policy, learning curve |
| `/api/models`, `/api/models/{id}/history` | model versions and decisions; reconstructed history |
| `/api/synthetic` | batches with quality-control results |
| `/api/memory`, `POST /api/memory/search`, `/api/memory/trace/{id}` | memory tiers, traceable retrieval |
| `/api/metrics?names=…`, `/api/resources` | metric history by cycle; resource samples |
| `/api/reports`, `/api/reports/{n}?format=json\|markdown\|html` | daily reports |
| `/api/audit` | audit chain status and latest events |

Control endpoints (operator role):

| endpoint | action |
|---|---|
| `POST /api/control/pause`, `/api/control/resume` | pause or resume the scheduler |
| `POST /api/models/{id}/approve`, `/reject`, `/rollback` | promotion decisions |

Access:
- **Operator token.** Set `GENII_CONTINUAL_TOKEN` to require one; requests must then carry `Authorization: Bearer <token>`.
- **Viewer token.** `GENII_CONTINUAL_VIEW_TOKEN` gives a read-only role.
- **No tokens.** Reads are open, and control actions are accepted only from loopback.

## What happens in a cycle

| window | stage | what it does |
|---|---|---|
| 00–03 | ingestion | Loads CSV, TSV, JSON, JSONL, Parquet, XML, TXT/MD, PDF, DOCX, XLSX, SQLite, HDF5, NumPy, images, audio, video metadata, vector files, streams, HTTP and SQL. Detects schema (types, semantic types, units, keys), detects drift, validates (missing values, ranges, plausibility, exact and near duplicates), and versions each dataset with a unique id and an origin record. Splits records into train and evaluation holdout by a hash of the record id. |
| 03–06 | compression | Lossless: zstd/lz4/brotli, a columnar codec, Parquet and zstd dictionaries, checked byte-exact; content-defined chunking deduplicates across versions. Semantic: concept clustering. Statistical: PCA, redundancy, regularities. Neural: AE/VAE/VQ. Product quantisation; knowledge-graph embeddings. Each representation is scored on storage, reconstruction error, semantic retention, retrieval accuracy and downstream utility, and selected on that balance, not on size. The lossless archive is always kept. |
| 06–09 | synthesis | Extracts entities, relations and quantities with units, resolves entities, aligns to the ontology, and reconciles claims across sources. Separates source-asserted facts, corroborated facts, statistical associations (BH-corrected correlations, mutual information, Granger tests) and hypotheses. Keeps contradictions as contested claims. |
| 09–13 | training | Novelty-weighted step allocation; skips well-represented data; curriculum; experience replay with importance sampling; EWC; LwF; optional LoRA, distillation and online mode. Each task gets a time share of the window. |
| 13–16 | relearning | Detects forgetting (paired significance tests against each task's best and the production model), then rehearses weak and forgotten material, including tasks the last report prioritised. |
| 16–19 | synthetic expansion | Programmatic derivations from established facts, Gaussian copula, VAE, agent-based simulation (also GAN, diffusion, transformer). Quality control covers fabricated facts, contradictions, drift, mode collapse, duplicates, copying (distance to the closest record) and utility against held-out real data. Approved data is labelled synthetic and capped in the training mix. |
| 19–22 | evaluation | Scores production and candidate on every task, frozen benchmark suites, fact probes and retrieval. Computes J and the gates. Independent validation reloads both checkpoints and runs a paired Wilcoxon test in the statistics engine. |
| 22–24 | consolidation | Moves items between memory tiers (raw, compressed, semantic, procedural, neural), prunes superseded artifacts, persists the embedder, and writes the daily report (sections A–K, with historical comparison and next-cycle priorities). |

## Safety properties

- **Immutable archive.** Raw data is written once into a content-addressed object store that refuses overwrites.
- **Versioning.** Every dataset version, task manifest, synthetic batch and model checkpoint is versioned and hashed.
- **Reproducibility.** Seeds, config hash, task manifests and the parent model are recorded with every candidate. `genii-continual history` rebuilds a model's history and verifies its checkpoints.
- **Evaluation isolation.** Holdout records are assigned by hash and kept in an evaluation vault; the trainer refuses any batch that contains a holdout example (`LeakageError`).
- **No silent synthetic facts.** Hypotheses and statistical associations never enter training as facts. Synthetic data is labelled, stored apart from real data, capped, and only used after quality control.
- **Gated promotion.** A candidate is promoted only if it passes all three gates: no significant task regression, objective gain, and independent validation. `promotion.mode: manual` makes passing candidates wait for an operator. Rollback restores any earlier accepted version.
- **Audit.** Every decision and stage is appended to a hash-chained audit log; `verify` checks the chain.
- **Resource limits.** Memory, disk and GPU limits throttle or stop work before the machine is exhausted.

## Models

`learning.model.adapter` selects the model:

| adapter | model | notes |
|---|---|---|
| `genii_specialist` (default) | decoder-only transformer with byte tokenizer | optional mixture of experts and sparse (local/strided) attention; trains on CPU |
| `huggingface` | any local causal LM directory | GENII base or specialist checkpoints |
| `genii_remote` | GENII platform endpoint | the platform performs training and scoring |

`distributed.backend` enables PyTorch DDP across processes. Optimisation:
- mixed precision, gradient checkpointing and gradient accumulation;
- adaptive batch size and learning rate;
- dynamic sampling.

## Tests and benchmarks

```bash
python -m pytest -q                                   # 58 tests (59 with PostgreSQL): every subsystem, end-to-end cycles, API roles, Rust parity
GENII_CONTINUAL_TEST_PG_URL=postgresql+psycopg://user@host/db python -m pytest -q -k postgresql   # a full cycle on PostgreSQL (drops and recreates the schema)
GENII_CONTINUAL_NATIVE=0 python -m pytest -q          # the same suite on the pure-Python kernels
cd rust/genii-core && cargo test --release            # Rust unit tests
cd dashboard && gradle test                           # dashboard unit tests
python benchmarks/strategy_comparison.py --steps 60   # continual-learning strategies under one protocol
python benchmarks/compression_benchmark.py            # every compression method on every sample dataset
```

## Layout

```
genii-continual/
├── genii_continual/        Python engine (see genii_continual/README.md)
│   ├── main.py             CLI
│   ├── config.yaml         configuration (every key documented)
│   ├── requirements.txt
│   ├── core/ ingestion/ compression/ synthesis/ learning/ synthetic/ memory/
│   ├── optimisation/ evaluation/ infrastructure/ reporting/ api/
│   └── tests/
├── rust/genii-core/        native backend (PyO3) and the genii-scan tool
├── r/genii_stats.R         statistics engine
├── dashboard/              Kotlin desktop dashboard
├── benchmarks/             strategy and compression benchmarks
├── samples/                sample dataset generator (three daily arrivals)
└── docs/MATHEMATICS.md
```

## Limits

- **Model size.** The default model is small (546k parameters), so a full experiment runs on a laptop CPU in minutes. Production use points the `huggingface` or `genii_remote` adapter at a GENII model; the training procedures are the same.
- **External services.** Qdrant, Neo4j, S3 object storage, sentence-transformer embeddings and the GENII remote adapter are implemented against their client libraries but need those services to run. The test suite uses the local equivalents.
- **GPU utilisation.** It is reported only when NVML is available; the dashboard shows "none" on CPU-only machines and never estimates it.
