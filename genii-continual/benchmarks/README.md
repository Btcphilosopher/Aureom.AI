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
