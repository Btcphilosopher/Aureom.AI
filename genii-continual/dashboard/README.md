# GENII-CONTINUAL dashboard

A Kotlin desktop dashboard (Compose for Desktop) for the GENII-CONTINUAL engine.

Every number on screen comes from the engine's API. A value the backend has not measured is shown as `—`. When the API cannot be reached, the last data stays on screen and is marked STALE or DISCONNECTED, never replaced by estimates.

## Run

Start the API from the Python project:

```bash
genii-continual serve
```

Or run the API with the scheduler in the same process:

```bash
genii-continual serve --with-scheduler
```

Then open the dashboard:

```bash
cd dashboard
gradle run
```

Options can be passed as arguments or environment variables:

| option | default | meaning |
|---|---|---|
| `--url` | `GENII_CONTINUAL_API`, else `http://127.0.0.1:8470` | API base |
| `--token` | `GENII_CONTINUAL_TOKEN` or `GENII_CONTINUAL_VIEW_TOKEN` | bearer token |
| `--interval` | 5 | polling interval in seconds; all endpoints refresh every third poll or when the stage changes |
| `--section N` | 0 | section to open (0–9) |
| `--size WxH` | 1600x1000 | window size |

Example:

```bash
gradle run --args="--url http://host:8470 --interval 3"
```

Package a native installer (deb, dmg or msi, for the build platform):

```bash
gradle packageDistributionForCurrentOS
```

## Sections

| # | section | shows |
|---|---|---|
| 1 | CONTINUAL ENGINE | Cycle, stage, progress, mode and cycle clock. The interactive 24-hour timeline: planned windows and actual runs; hover a row for its numbers, click it for details. Pause/resume. Production model; approve or reject candidates awaiting approval. Engine backends, audit chain, cycle history. |
| 2 | DATA INGESTION | Records processed, dataset size, validation results, per-cycle arrivals, datasets with versions and sources. |
| 3 | COMPRESSION ENGINE | Compressed size and ratios. Every method with its fidelity: reconstruction error, semantic retention, retrieval, downstream. |
| 4 | KNOWLEDGE SYNTHESIS | Entities, relationships and claims by epistemic status, contested claims, hypotheses. |
| 5 | NEURAL RELEARNING | Parameters, parameters updated, throughput, accuracy-matrix heatmap, ACC/BWT/FWT/forgetting, forgetting by task, strategies, model lineage with gate results. |
| 6 | SYNTHETIC DATA | Batches by generator with quality-control results and verdicts. |
| 7 | MEMORY CONSOLIDATION | Memory tiers, semantic index, procedural memory, RSS, system memory, GPU. Traceable search over semantic memory. |
| 8 | KNOWLEDGE GRAPH | Force-directed graph with edge colour by epistemic status and a status filter. Click a node for its claims, relationships, provenance and version history. |
| 9 | PERFORMANCE ANALYTICS | The objective J and each term, plus transfer, throughput, loss, relearning gain, stage times, memory and KG growth, all across cycles. |
| 10 | 24-HOUR REPORT | The daily intelligence reports, rendered from the engine's Markdown. |

Two headline rows are always visible:
- records processed, dataset size, compressed size, compression ratio, unique concepts, KG size, training examples;
- parameters updated, throughput, GPU utilisation, memory, knowledge retention, validation performance, cycle progress.

## Headless check

`snapshot` renders sections from a running API to PNG files without a display:

```bash
gradle snapshot -Purl=http://127.0.0.1:8470 -Psection=all -Pout=build/snapshots/dashboard.png
```

This is how the dashboard is verified in CI-like environments. Unit tests:

```bash
gradle test
```

The tests cover formatting, null-safe JSON access, timeline geometry and the graph layout.
