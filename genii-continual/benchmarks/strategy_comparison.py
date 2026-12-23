"""Compare continual-learning strategies under one evaluation framework.

Every strategy starts from the same initial weights (same seed) and learns the same task sequence (the sample
arrivals of cycles 1..3, in arrival order) with the same step budget. After each task the model is scored on every
task seen so far, which gives the accuracy matrix R[i, j]. Reported per strategy:

  average accuracy (final row), backward transfer (BWT < 0 means forgetting), forward transfer (vs the initial
  model), forgetting (mean drop from each task's best), holdout score (generalisation), fact-probe accuracy,
  compute seconds and learning efficiency (accuracy gained per compute-minute), plus the Pareto front over
  (accuracy ↑, forgetting ↓, compute ↓).

    python benchmarks/strategy_comparison.py --workspace /tmp/bench --steps 60
"""

from __future__ import annotations

import argparse
import json
import math
import time
from pathlib import Path
from typing import Any

import numpy as np
import torch

from common import build_tasks, prepare, runtime

CONFIGS: dict[str, list[str]] = {
    "naive": ["naive"],
    "replay": ["replay"],
    "ewc": ["ewc"],
    "lwf": ["lwf"],
    "distillation": ["distillation", "replay"],
    "lora": ["lora"],
    "online": ["online"],
    "curriculum": ["curriculum"],
    "combined": ["replay", "ewc", "lwf", "curriculum"],
}


def run_strategy(rt: Any, name: str, strategies: list[str], tasks: list[Any], steps: int) -> dict[str, Any]:
    from genii_continual.evaluation.learning_metrics import (
        AccuracyMatrix,
        learning_efficiency,
        retention_score,
        score_task,
    )
    from genii_continual.infrastructure.model_adapter import make_model
    from genii_continual.learning.continual_finetuning import PEFT
    from genii_continual.learning.incremental_learning import IncrementalTrainer, TrainConfig
    from genii_continual.learning.tasks import EvaluationVault

    torch.manual_seed(rt.settings.seed)
    model = make_model(rt.settings)
    baseline = {t.id: retention_score(model, t) for t in tasks}
    cfg = TrainConfig.from_settings(rt.settings, strategies=strategies, steps=steps)
    vault = EvaluationVault(rt.db, rt.settings.ingestion.holdout_fraction)
    trainer = IncrementalTrainer(model, cfg, vault)
    matrix = AccuracyMatrix([t.id for t in tasks], baseline=baseline)
    seconds = 0.0
    curve = []
    for i, task in enumerate(tasks):
        if "distillation" in strategies:
            trainer.teacher = model.frozen_copy()  # distil from the model as it was before this task
        started = time.time()
        report = trainer.train_task(task, steps=steps)
        if model.has_lora():
            PEFT.merge(model)
        seconds += time.time() - started
        seen = tasks[: i + 2]  # learned tasks, plus the next one before it is learned (forward transfer)
        matrix.add_row(task.id, {t.id: retention_score(model, t) for t in seen})
        curve.append({"task": task.id, "loss_first": report.loss_first, "loss_last": report.loss_last,
                      "steps": report.steps})
    metrics = matrix.metrics([t.id for t in tasks])
    final = {t.id: score_task(model, t).to_dict() for t in tasks}
    holdout = [s["holdout"] for s in final.values() if s["holdout"] is not None and not math.isnan(s["holdout"])]
    probes = [s["probe_holdout"] for s in final.values() if s.get("probe_holdout") is not None]
    gain = metrics["average_accuracy"] - float(np.mean(list(baseline.values())))
    return {"strategy": name, "components": strategies, "average_accuracy": metrics["average_accuracy"],
            "backward_transfer": metrics["backward_transfer"], "forward_transfer": metrics["forward_transfer"],
            "forgetting": metrics["forgetting"], "holdout": float(np.mean(holdout)) if holdout else None,
            "fact_probe_holdout": float(np.mean(probes)) if probes else None, "seconds": seconds,
            "learning_efficiency": learning_efficiency(gain, seconds), "matrix": matrix.to_dict(), "curve": curve}


def pareto(results: list[dict[str, Any]]) -> list[str]:
    from genii_continual.evaluation.learning_metrics import pareto_front

    pts = [{"acc": r["average_accuracy"], "forg": r["forgetting"], "sec": r["seconds"]} for r in results]
    return [results[i]["strategy"] for i in pareto_front(pts, ["acc"], ["forg", "sec"])]


def render(results: list[dict[str, Any]], front: list[str], meta: dict[str, Any]) -> str:
    def f(v: Any, d: int = 4) -> str:
        return "—" if v is None or (isinstance(v, float) and math.isnan(v)) else f"{v:.{d}f}"

    lines = ["# Continual-learning strategy comparison", "",
             f"{meta['tasks']} tasks in arrival order, {meta['steps']} steps per task, model "
             f"{meta['parameters']:,} parameters, seed {meta['seed']}. Same initial weights for every strategy.", "",
             "| strategy | components | avg accuracy | BWT | FWT | forgetting | holdout | fact probes (holdout) | "
             "seconds | efficiency | Pareto |", "|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in sorted(results, key=lambda r: -r["average_accuracy"]):
        lines.append(f"| {r['strategy']} | {'+'.join(r['components'])} | {f(r['average_accuracy'])} | "
                     f"{f(r['backward_transfer'])} | {f(r['forward_transfer'])} | {f(r['forgetting'])} | "
                     f"{f(r['holdout'])} | {f(r['fact_probe_holdout'])} | {f(r['seconds'], 1)} | "
                     f"{f(r['learning_efficiency'])} | {'★' if r['strategy'] in front else ''} |")
    lines += ["", "BWT: mean change on earlier tasks after learning later ones (negative = forgetting). FWT: score on a "
              "task just before learning it, minus the initial model's. Efficiency: average-accuracy gain per "
              "compute-minute."]
    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--workspace", default=str(Path(__file__).resolve().parent / "workspace"))
    ap.add_argument("--steps", type=int, default=60)
    ap.add_argument("--cycles", type=int, default=3)
    ap.add_argument("--strategies", default=",".join(CONFIGS))
    ap.add_argument("--max-tasks", type=int, default=0, help="limit the task sequence (0 = all)")
    ap.add_argument("--out", default=str(Path(__file__).resolve().parent / "results"))
    args = ap.parse_args()
    rt = runtime(Path(args.workspace), stats={"engine": "auto"})
    cycle_ids = prepare(rt, args.cycles)
    tasks = build_tasks(rt, cycle_ids)
    if args.max_tasks:
        tasks = tasks[: args.max_tasks]
    from genii_continual.infrastructure.model_adapter import make_model

    meta = {"tasks": len(tasks), "steps": args.steps, "seed": rt.settings.seed,
            "parameters": make_model(rt.settings).n_parameters(), "task_ids": [t.id for t in tasks]}
    results = []
    for name in args.strategies.split(","):
        print(f"[{name}] training {len(tasks)} tasks × {args.steps} steps", flush=True)
        results.append(run_strategy(rt, name, CONFIGS[name], tasks, args.steps))
        r = results[-1]
        print(f"[{name}] avg acc {r['average_accuracy']:.4f}  BWT {r['backward_transfer']:.4f}  "
              f"forgetting {r['forgetting']:.4f}  {r['seconds']:.1f}s", flush=True)
    front = pareto(results)
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "strategy_comparison.json").write_text(json.dumps({"meta": meta, "results": results, "pareto": front},
                                                             indent=1, default=str))
    md = render(results, front, meta)
    (out / "strategy_comparison.md").write_text(md)
    print(md)


if __name__ == "__main__":
    main()
