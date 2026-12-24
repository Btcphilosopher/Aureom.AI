"""Generalisation tests beyond held-out loss.

* ``generalisation_gap`` – held-out loss minus retention (training-sample) loss per task; a growing gap means the
  model memorises instead of generalising.
* ``forward_transfer`` – the score on a new task's held-out examples *before* it is trained on, compared with the
  initial model: did earlier learning help with unseen material?
* ``prompt_robustness`` – fact probes re-asked in different surface forms (separators, capitalisation, natural
  language templates). Knowledge that only works in one format is not knowledge; the test reports accuracy per
  form and the agreement between forms.
* ``cross_domain`` – mean held-out score grouped by domain, exposing domains the model fails to generalise to.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from ..learning.tasks import Task
from .learning_metrics import probe_accuracy

TEMPLATES = {
    "canonical": lambda s, r: f"{s} | {r} |",
    "lower": lambda s, r: f"{s.lower()} | {r} |",
    "colon": lambda s, r: f"{s} — {r}:",
    "question": lambda s, r: f"What is the {r} of {s}?",
}


def generalisation_gap(scores: dict[str, dict[str, Any]]) -> dict[str, Any]:
    gaps = {t: s["holdout_loss"] - s["retention_loss"] for t, s in scores.items()
            if s.get("holdout_loss") is not None and s.get("retention_loss") is not None
            and not math.isnan(s["holdout_loss"]) and not math.isnan(s["retention_loss"])}
    return {"mean_gap": float(np.mean(list(gaps.values()))) if gaps else float("nan"), "by_task": gaps}


def _split_prompt(prompt: str) -> tuple[str, str] | None:
    parts = [p.strip() for p in prompt.split("|")]
    if len(parts) >= 2 and parts[0] and parts[1]:
        return parts[0], parts[1]
    return None


def prompt_robustness(adapter: Any, tasks: list[Task], max_probes: int = 64) -> dict[str, Any]:
    probes = [p for t in tasks if t.kind == "facts" for p in t.probes if p["split"] == "train"][:max_probes]
    if not probes:
        return {"n": 0}
    out: dict[str, Any] = {"n": len(probes), "by_form": {}}
    answers: dict[str, list[bool]] = {}
    for name, template in TEMPLATES.items():
        variant = []
        for p in probes:
            sr = _split_prompt(p["prompt"])
            if sr is None:
                continue
            variant.append({**p, "prompt": template(*sr)})
        acc, _ = probe_accuracy(adapter, variant)
        out["by_form"][name] = acc
        # per-probe correctness for agreement
        correct = []
        for v in variant:
            a, _ = probe_accuracy(adapter, [v])
            correct.append(a == 1.0)
        answers[name] = correct
    forms = list(answers)
    if len(forms) > 1 and all(len(answers[f]) == len(answers[forms[0]]) for f in forms):
        agree = np.mean([len({answers[f][i] for f in forms}) == 1 for i in range(len(answers[forms[0]]))])
        out["agreement"] = float(agree)
    out["mean_accuracy"] = float(np.nanmean(list(out["by_form"].values())))
    return out


def cross_domain(scores: dict[str, dict[str, Any]], domains: dict[str, str]) -> dict[str, float]:
    grouped: dict[str, list[float]] = {}
    for task_id, s in scores.items():
        if s.get("holdout") is None or math.isnan(s["holdout"]):
            continue
        grouped.setdefault(domains.get(task_id, "unknown"), []).append(s["holdout"])
    return {d: float(np.mean(v)) for d, v in grouped.items()}


def forward_transfer(before_training: dict[str, float], initial_model: dict[str, float]) -> dict[str, Any]:
    common = [t for t in before_training if t in initial_model]
    deltas = {t: before_training[t] - initial_model[t] for t in common}
    return {"mean": float(np.mean(list(deltas.values()))) if deltas else float("nan"), "by_task": deltas}
