# genii_continual — package map

Installation, operation and the experiment are covered in the [project README](../README.md); the mathematics is in [docs/MATHEMATICS.md](../docs/MATHEMATICS.md). This file says where each part of the system lives.

| package | module | responsibility |
|---|---|---|
| `core` | `runtime.py` | builds the shared services (settings, database, object store, KG, memory, embedder, stats engine, resources) |
| | `continual_engine.py` | the eight stage handlers, M(t+1) = R(M(t), C(D), K(D), S(D)) |
| | `cycle_scheduler.py` | 24-hour cycle: realtime/accelerated/continuous clocks, dynamic plans, pause/resume, resumable work units |
| | `learning_controller.py` | training, relearning, evaluation, promotion gates, independent validation, approve/reject/rollback |
| | `model_state.py` | baseline/production/candidate versions and per-version learner state (replay, EWC, sampler) |
| `ingestion` | `data_loader.py` | loaders for every format and modality |
| | `streaming_ingestion.py` | JSONL streams (offsets), HTTP cursor APIs, SQL incremental pulls, Qdrant collections |
| | `schema_detector.py` | types, semantic types, units from names and values, keys, schema drift |
| | `data_validator.py` | missing values, ranges, physical plausibility, exact and MinHash near duplicates |
| | `provenance.py` | dataset ids, versions, origin records, lineage |
| | `pipeline.py` | ingestion stage: scan, load, validate, version, archive, hash split |
| `compression` | `lossless_compression.py` | codecs, columnar codec, Parquet, zstd dictionaries, byte-exact verification |
| | `semantic_compression.py` | concept clustering with retention and retrieval measurement |
| | `statistical_compression.py` | PCA, redundant columns, sparse coding, regularities |
| | `neural_compression.py` | AE / VAE / VQ autoencoders, product quantisation |
| | `knowledge_compression.py` | records → KG facts and graph embeddings |
| | `compression_metrics.py`, `engine.py` | multi-criteria scoring and selection per dataset version |
| `synthesis` | `ontology.py` | canonical attributes, units, relation synonyms |
| | `knowledge_extractor.py` | entities, relations and quantities from text and tables |
| | `entity_resolution.py` | alias resolution and merging |
| | `relationship_discovery.py` | correlations (BH), mutual information, Granger tests |
| | `hypothesis_generator.py` | gaps, analogies and causal hypotheses (never training facts) |
| | `knowledge_synthesiser.py` | the synthesis stage: claims, corroboration, contradictions, statuses |
| `learning` | `tasks.py` | task building, evaluation vault, leakage checks, fact probes |
| | `incremental_learning.py` | trainer: strategies, budgets, deadlines, online mode |
| | `experience_replay.py` | prioritised replay with importance-sampling weights |
| | `elastic_consolidation.py` | online EWC (Fisher, anchors) |
| | `knowledge_distillation.py` | LwF and teacher distillation |
| | `continual_finetuning.py` | LoRA / PEFT (inject, train, merge) |
| | `curriculum_learning.py` | difficulty scoring and pacing |
| `synthetic` | `data_generator.py` | programmatic, copula, VAE, GAN, diffusion, transformer, agent-based generators |
| | `quality_control.py`, `distribution_monitor.py` | fabrication, contradiction, drift, collapse, copying, utility checks |
| | `synthetic_validator.py` | the expansion stage: generate, check, label, store |
| `memory` | `raw_memory.py` | immutable content-addressed archive with content-defined chunking |
| | `vector_memory.py` | numpy / IVF-PQ / FAISS / Qdrant vector indexes with filters |
| | `semantic_memory.py` | traceable retrieval by similarity, entity, date, source, subject |
| | `knowledge_graph.py` | versioned nodes, edges, claims, evidence; contradictions kept |
| | `memory_consolidation.py` | tier movement, pruning, procedural memory |
| `optimisation` | `training_optimizer.py` | mixed precision, accumulation, adaptive batch and LR, dynamic sampling |
| | `adaptive_scheduler.py`, `compute_allocator.py`, `resource_monitor.py` | stage planning, step allocation, resource limits |
| `evaluation` | `learning_metrics.py` | task scores, accuracy matrix (ACC/BWT/FWT/forgetting), objective J, Pareto front |
| | `retention_benchmarks.py`, `generalisation_tests.py` | frozen benchmark suites, holdout and probe tests |
| | `forgetting_detector.py`, `compression_benchmarks.py` | significance-tested forgetting; compression benchmarks |
| `infrastructure` | `database.py` | SQLAlchemy schema (SQLite or PostgreSQL), metrics, controls, hash-chained audit |
| | `object_store.py` | local or S3 immutable object storage |
| | `model_adapter.py` | GENII specialist transformer, Hugging Face and GENII remote adapters |
| | `checkpoint_manager.py`, `distributed_training.py` | hashed checkpoints and lineage; DDP |
| | `embedding_models.py`, `stats_engine.py` | embedders; the R/Python statistics bridge |
| `reporting` | `daily_report.py`, `learning_history.py`, `dataset_analytics.py` | report A–K, history reconstruction, dataset analytics |
| `api` | `routes.py`, `schemas.py` | FastAPI telemetry and control |
| `common` | `config.py`, `native.py`, … | settings, Rust bridge with Python fallbacks, hashing, ids, units |
