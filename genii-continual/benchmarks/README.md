# Benchmarks

Both scripts build their data the way the engine does. They deliver the sample arrivals cycle by cycle and run ingestion, compression and synthesis into a workspace (default `benchmarks/workspace`, reused between runs). Results are written to `benchmarks/results/` as JSON and Markdown.

## Continual-learning strategies

```bash
python benchmarks/strategy_comparison.py --steps 60
```

Options:
- `--strategies naive,replay,ewc,...` limits the set;
- `--max-tasks N` shortens the task sequence.

Each strategy:
- starts from the same initial weights;
- learns the same task sequence (the arrivals of cycles 1–3, in order) with the same step budget;
- is scored on every task seen so far after each task, plus the next task before it is learned.

The strategies:

| strategy | components |
|---|---|
| naive | fine-tuning only |
| replay | prioritised experience replay |
| ewc | elastic weight consolidation |
| lwf | learning without forgetting |
| distillation | teacher distillation + replay |
| lora | low-rank adapters, merged after each task |
| online | single pass, streaming order |
| curriculum | easy-to-hard ordering |
| combined | the engine default: replay + EWC + LwF + curriculum |

Reported per strategy:
- average accuracy;
- backward and forward transfer;
- forgetting;
- holdout score;
- fact-probe accuracy;
- compute seconds;
- learning efficiency;
- membership of the Pareto front over (accuracy ↑, forgetting ↓, compute ↓).

## Compression

```bash
python benchmarks/compression_benchmark.py
```

For every sample dataset it runs:
- every lossless codec and layout, each verified byte-exact;
- statistical compression, with its reconstruction error;
- semantic compression, with retention and retrieval accuracy.

It also gives the engine's per-method results across all cycles and the throughput of the native kernels against the Python implementations.

## Results

The runs below are committed in [`results/`](results/). They used the sample arrivals of cycles 1–3, on 4 CPU cores with no GPU.

### Strategies

15 tasks, 40 steps per task, seed 20261223. Two runs gave identical accuracy, transfer and forgetting figures; only the wall-clock seconds differ between runs.

| strategy | avg accuracy | BWT | FWT | forgetting | seconds | Pareto |
|---|---|---|---|---|---|---|
| distillation + replay | 0.717 | −0.081 | 0.394 | 0.109 | 62 | ★ |
| combined (engine default) | 0.705 | −0.080 | 0.390 | 0.104 | 72 | ★ |
| replay | 0.692 | −0.122 | 0.381 | 0.146 | 71 | |
| online | 0.419 | −0.017 | 0.263 | 0.108 | 8 | ★ |
| lwf | 0.370 | −0.430 | 0.325 | 0.431 | 26 | |
| curriculum | 0.144 | −0.646 | 0.224 | 0.647 | 27 | |
| ewc | 0.138 | −0.687 | 0.244 | 0.688 | 24 | |
| naive | 0.109 | −0.705 | 0.220 | 0.705 | 22 | |
| lora | 0.094 | −0.112 | 0.080 | 0.121 | 19 | |

What the results show:
- Rehearsal is what prevents forgetting at this scale. Every strategy with replay keeps forgetting near 0.1; without it, fine-tuning forgets about 70 % of what it learned.
- EWC and LwF on their own help little. They add a small gain on top of replay, which is why the engine combines them.
- Online learning forgets least of all, but it learns less: a single pass with no repeated steps.
- LoRA also forgets little, because few parameters change. But a rank-limited adapter on a 0.5 M-parameter model learns little in 40 steps. It is meant for large models through the Hugging Face adapter, not the built-in model.

### Compression

Run on every current dataset version, with the engine's codecs and level:
- The best lossless ratio per dataset ranges from 1.2× to 7.3×, and every lossless result is verified byte-exact.
- Across all cycles, 593,624 dataset bytes are stored in 91,482 bytes (6.49×).

The selection rule is what keeps lossy methods with high ratios out of the selected representation:

| method | ratio | fidelity | selected |
|---|---|---|---|
| knowledge graph | 25.6× | semantic retention 0.33 | no: retention below 0.9 |
| product quantisation | 6.3× | reconstruction error 0.47 | no |
| statistical (PCA) | 3.40× | reconstruction error 0.075 | no: qualifies, but csv+zstd is lossless at 3.45× |
| csv+zstd | 3.45× | exact | yes, where it is the best |

Native kernels against the Python implementations (identical output):

| kernel | Rust | Python | speed-up |
|---|---|---|---|
| content-defined chunking | 967 MB/s | 13 MB/s | 74× |
| MinHash signatures | 100,600 texts/s | 12,800 texts/s | 7.9× |

