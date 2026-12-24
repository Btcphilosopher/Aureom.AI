"""The daily intelligence report, produced at the end of every cycle.

Sections
  A  dataset changes                         G  previous knowledge retained
  B  compression statistics                  H  previously learned information forgotten or degraded
  C  newly discovered relationships          I  benchmark improvements or regressions
  D  new knowledge representations           J  computational costs
  E  synthetic data generated                K  recommended learning priorities for the next cycle
  F  training completed

Every number comes from the database (stage runs, evaluations, metrics, the knowledge graph); nothing is estimated
for presentation. Each section compares the cycle with earlier cycles. The report is written as JSON (for the
API and dashboard), Markdown and HTML under ``reports/cycle_<n>/``. Section K's priorities are also stored as a
control value; the next cycle's relearning stage gives extra weight to the tasks named there.
"""

from __future__ import annotations

import html
import json
import math
from typing import Any

from sqlalchemy import select

from ..common.ids import new_id, utcnow
from ..evaluation.compression_benchmarks import cycle_summary
from ..infrastructure.database import (
    CycleRow,
    DatasetRow,
    EvaluationRow,
    HypothesisRow,
    KGClaimRow,
    KGEdgeRow,
    KGEvidenceRow,
    KGNodeRow,
    KGNodeVersionRow,
    ModelVersionRow,
    ReportRow,
    StageRunRow,
    SyntheticBatchRow,
    TaskRow,
)
from ..memory.knowledge_graph import Status
from . import dataset_analytics as da
from . import learning_history as lh

PRIORITIES_KEY = "report.priorities"


def human_bytes(n: Any) -> str:
    v = _num(n)
    if v is None:
        return "—"
    for unit in ("B", "KB", "MB", "GB", "TB"):
        if abs(v) < 1024 or unit == "TB":
            return f"{v:.0f} {unit}" if unit == "B" else f"{v:.2f} {unit}"
        v /= 1024
    return f"{v:.2f} TB"

HISTORY_METRICS = ["objective.J", "objective.I", "objective.G", "objective.R", "objective.E", "objective.F",
                   "learning.average_accuracy", "learning.backward_transfer", "learning.forgetting",
                   "compression.ratio_lossless", "kg.nodes", "kg.edges", "kg.contested", "synthesis.claims",
                   "synthetic.generated", "synthetic.approved", "training.steps", "training.tokens",
                   "training.seconds", "relearning.steps", "ingestion.records_new"]


def _num(v: Any) -> float | None:
    if isinstance(v, (int, float)) and not (isinstance(v, float) and (math.isnan(v) or math.isinf(v))):
        return float(v)
    return None


def _fmt(v: Any, digits: int = 4) -> str:
    n = _num(v)
    if n is None:
        return "—" if v is None else str(v)
    if float(n).is_integer() and (abs(n) >= 1 or isinstance(v, int) or n == 0):
        return f"{int(n):,}"
    return f"{n:.{digits}f}"


class DailyReport:
    def __init__(self, rt: Any) -> None:
        self.rt = rt
        self.db = rt.db
        self.store = rt.store

    # ------------------------------------------------------------------------------------------- gathering
    def _cycle(self, cycle_id: str) -> CycleRow:
        with self.db.session() as s:
            row = s.get(CycleRow, cycle_id)
            if row is None:
                raise KeyError(cycle_id)
            return row

    def _scores(self, model_version_id: str | None, cycle_id: str) -> dict[str, dict[str, float]]:
        if not model_version_id:
            return {}
        out: dict[str, dict[str, float]] = {}
        with self.db.session() as s:
            for r in s.execute(select(EvaluationRow).where(EvaluationRow.model_version_id == model_version_id,
                                                           EvaluationRow.cycle_id == cycle_id)).scalars():
                out.setdefault(r.task_id, {})[r.metric] = r.value
        return out

    def _task_names(self) -> dict[str, str]:
        numbers = {c.id: c.number for c in lh.cycles(self.db)}
        with self.db.session() as s:
            datasets = {d.id: d.name for d in s.execute(select(DatasetRow)).scalars()}
            return {t.id: (f"{datasets.get(t.dataset_id, t.domain)} ({t.domain})" if t.kind == "records"
                           else f"facts learned in cycle {numbers.get(t.created_cycle_id, '?')}")
                    for t in s.execute(select(TaskRow)).scalars()}

    def section_a(self, cycle_id: str) -> dict[str, Any]:
        out = da.changes(self.db, cycle_id)
        out["totals"] = da.totals(self.db)
        return out

    def section_b(self, cycle_id: str) -> dict[str, Any]:
        summary = cycle_summary(self.db, cycle_id)
        return {"summary": summary, "by_method": da.compression_by_method(self.db, cycle_id),
                "storage": da.totals(self.db)}

    def section_c(self, cycle_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            ev = list(s.execute(select(KGEvidenceRow).where(KGEvidenceRow.cycle_id == cycle_id,
                                                            KGEvidenceRow.edge_id.is_not(None))).scalars())
            edge_ids = sorted({e.edge_id for e in ev})
            edges = [s.get(KGEdgeRow, i) for i in edge_ids]
            labels = {n.id: n.label for n in s.execute(select(KGNodeRow).where(KGNodeRow.id.in_(
                {e.src_id for e in edges if e} | {e.dst_id for e in edges if e}))).scalars()}
            created = list(s.execute(select(HypothesisRow).where(HypothesisRow.created_cycle_id == cycle_id)).scalars())
            resolved = list(s.execute(select(HypothesisRow).where(HypothesisRow.resolved_cycle_id == cycle_id)).scalars())
            contested_claims = list(s.execute(select(KGClaimRow).where(KGClaimRow.status == Status.CONTESTED)).scalars())
            claim_ids_this_cycle = {e.claim_id for e in s.execute(select(KGEvidenceRow).where(
                KGEvidenceRow.cycle_id == cycle_id, KGEvidenceRow.claim_id.is_not(None))).scalars()}
            contested_now = [c for c in contested_claims if c.id in claim_ids_this_cycle]
            claim_nodes = {n.id: n.label for n in s.execute(select(KGNodeRow).where(
                KGNodeRow.id.in_({c.node_id for c in contested_now}))).scalars()}
        groups: dict[str, list[dict[str, Any]]] = {}
        for e in edges:
            if e is None or e.rel_type in {"describes", "mentioned_in", "has_variable"}:
                continue
            groups.setdefault(e.status, []).append({
                "subject": labels.get(e.src_id, e.src_id), "relation": e.rel_type,
                "object": labels.get(e.dst_id, e.dst_id), "confidence": e.confidence, "strength": e.strength,
                "p_value": e.p_value, "support": e.support})
        for items in groups.values():
            items.sort(key=lambda x: -(abs(x["strength"]) if x["strength"] is not None else x["confidence"]))
        return {
            "by_status": {k: {"count": len(v), "examples": v[:12]} for k, v in groups.items()},
            "classification_note": "source_asserted/corroborated/verified = established; statistical_association = "
                                   "measured association only; hypothesis = unverified, never used as training fact",
            "hypotheses_created": [{"kind": h.kind, "statement": h.statement} for h in created][:20],
            "hypotheses_created_count": len(created),
            "hypotheses_resolved": [{"kind": h.kind, "statement": h.statement, "status": h.status} for h in resolved][:20],
            "contested_this_cycle": [{"subject": claim_nodes.get(c.node_id, c.node_id), "attribute": c.attribute,
                                      "value": c.value_text, "unit": c.unit} for c in contested_now][:20],
        }

    def section_d(self, cycle_id: str, consolidation: dict[str, Any] | None) -> dict[str, Any]:
        with self.db.session() as s:
            versions = list(s.execute(select(KGNodeVersionRow).where(KGNodeVersionRow.cycle_id == cycle_id)).scalars())
            new_ids = {v.node_id for v in versions if v.version == 1}
            updated_ids = {v.node_id for v in versions if v.version > 1} - new_ids
            nodes = list(s.execute(select(KGNodeRow).where(KGNodeRow.id.in_(new_ids))).scalars()) if new_ids else []
        by_concept: dict[str, int] = {}
        for n in nodes:
            by_concept[n.concept] = by_concept.get(n.concept, 0) + 1
        metrics = lh.cycle_metrics(self.db, cycle_id)
        return {"new_nodes": len(new_ids), "updated_nodes": len(updated_ids), "new_by_concept": by_concept,
                "examples": [{"label": n.label, "concept": n.concept, "status": n.status} for n in nodes[:15]],
                "kg": self.rt.kg.stats(), "concepts_compressed": metrics.get("compression.concepts"),
                "memory_indexed": metrics.get("memory.indexed"), "facts_indexed": metrics.get("memory.facts_indexed"),
                "memory_tiers": (consolidation or {}).get("tiers"),
                "procedural": self.rt.procedural.summary()}

    def section_e(self, cycle_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            batches = list(s.execute(select(SyntheticBatchRow).where(SyntheticBatchRow.cycle_id == cycle_id)).scalars())
            used = list(s.execute(select(SyntheticBatchRow).where(SyntheticBatchRow.used_in_training > 0)).scalars())
        rows = []
        for b in batches:
            qc = b.qc_json or {}
            rows.append({"id": b.id, "generator": b.generator, "generated": b.n_generated, "approved": b.n_approved,
                         "rejections": qc.get("reasons", {}),
                         "batch_reasons": [qc["batch_rejected"]] if qc.get("batch_rejected") else []})
        return {"batches": rows, "generated": sum(r["generated"] for r in rows),
                "approved": sum(r["approved"] for r in rows),
                "rejected_batches": sum(1 for r in rows if not r["approved"]),
                "label": "all synthetic rows are stored separately (synthetic/), labelled origin=synthetic, capped in "
                         "training and excluded from evaluation",
                "used_in_training_total": sum(b.used_in_training for b in used)}

    def section_f(self, cycle_id: str) -> dict[str, Any]:
        with self.db.session() as s:
            runs = {r.stage: r for r in s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle_id)).scalars()}
            models = list(s.execute(select(ModelVersionRow).where(ModelVersionRow.cycle_id == cycle_id)
                                    .order_by(ModelVersionRow.created_at)).scalars())
        names = self._task_names()
        training = runs.get("training")
        relearning = runs.get("relearning")
        t_res = training.result_json if training else {}
        r_res = relearning.result_json if relearning else {}
        return {"status": training.status if training else None,
                "tasks_trained": [{"id": t, "name": names.get(t, t)} for t in t_res.get("trained", []) or []],
                "allocation": t_res.get("allocation", []),
                "per_task": [{"task": names.get(r.get("task_id"), r.get("task_id")), "steps": r.get("steps"), "loss_first": r.get("loss_first"),
                              "loss_last": r.get("loss_last"), "examples": r.get("examples"),
                              "replayed": r.get("replay_examples"), "synthetic": r.get("synthetic_examples"),
                              "stopped": r.get("stopped")} for r in t_res.get("reports", []) or []],
                "relearning": {"status": relearning.status if relearning else None,
                               "targets": [{**t, "name": names.get(t["task_id"], t["task_id"])}
                                           for t in r_res.get("targets", [])],
                               "gains": r_res.get("gains", {}),
                               "purged_from_replay": r_res.get("purged_from_replay")},
                "model_versions": [{"id": m.id, "kind": m.provenance_json.get("kind"), "status": m.status,
                                    "parent": m.parent_id, "parameters": m.n_parameters,
                                    "parameters_updated": m.n_parameters_updated,
                                    "steps": m.provenance_json.get("steps")} for m in models],
                "replay": t_res.get("replay"), "ewc": t_res.get("ewc")}

    def _decision(self, cycle: CycleRow) -> dict[str, Any]:
        return (cycle.objective_json or {}).get("decision") or {}

    def section_g_h(self, cycle: CycleRow) -> tuple[dict[str, Any], dict[str, Any]]:
        obj = cycle.objective_json or {}
        prod, cand = obj.get("production"), obj.get("candidate")
        p_scores = self._scores(prod, cycle.id)
        c_scores = self._scores(cand, cycle.id) if cand else {}
        names = self._task_names()
        best = {}
        with self.db.session() as s:
            accepted = {r.id for r in s.execute(select(ModelVersionRow).where(
                ModelVersionRow.status.in_(["production", "archived"]))).scalars()}
            for r in s.execute(select(EvaluationRow).where(EvaluationRow.metric == "retention",
                                                           EvaluationRow.split == "retention")).scalars():
                if r.model_version_id in accepted:
                    best[r.task_id] = max(best.get(r.task_id, -1.0), r.value)
        status = self._decision(cycle).get("status")
        final = c_scores if status == "production" else p_scores
        retained, degraded, learned_now = [], [], []
        with self.db.session() as s:
            run = s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle.id,
                                                      StageRunRow.stage == "training")).scalars().first()
        this_cycle = set((run.result_json or {}).get("trained", []) or []) if run else set()
        trained_before = set(self.db.get_control("learning.trained_tasks", {"ids": []}).get("ids", [])) - this_cycle
        for task_id in this_cycle:
            sc = final.get(task_id, {})
            learned_now.append({"task": task_id, "name": names.get(task_id, task_id), "retention": sc.get("retention"),
                                "holdout": sc.get("holdout")})
        for task_id, sc in final.items():
            if task_id not in trained_before or task_id not in best:
                continue
            value = sc.get("retention")
            if value is None:
                continue
            drop = best[task_id] - value
            entry = {"task": task_id, "name": names.get(task_id, task_id), "retention": value,
                     "best_ever": best[task_id], "drop_from_best": drop,
                     "candidate": c_scores.get(task_id, {}).get("retention"),
                     "production": p_scores.get(task_id, {}).get("retention"),
                     "probe_train": sc.get("probe_train")}
            (degraded if drop > 0.01 else retained).append(entry)
        g = {"model_in_production": cand if status == "production" else prod, "decision": status,
             "retained": sorted(retained, key=lambda e: -e["retention"]), "n_retained": len(retained),
             "learned_this_cycle": sorted(learned_now, key=lambda e: -(e["retention"] or 0)),
             "mean_retention": (sum(e["retention"] for e in retained + degraded) / len(retained + degraded))
             if retained + degraded else None}
        decision = self._decision(cycle)
        h = {"degraded": sorted(degraded, key=lambda e: -e["drop_from_best"]), "n_degraded": len(degraded),
             "candidate_regressions_blocking": decision.get("blocking_regressions", []),
             "note": "drops are measured against the best score any accepted model has had on the task; a rejected "
                     "candidate's regressions never reach production",
             "facts_withdrawn": self.section_c(cycle.id)["contested_this_cycle"]}
        return g, h

    def section_i(self, cycle: CycleRow) -> dict[str, Any]:
        obj = cycle.objective_json or {}
        with self.db.session() as s:
            cand = s.get(ModelVersionRow, obj.get("candidate")) if obj.get("candidate") else None
            prod = s.get(ModelVersionRow, obj.get("production")) if obj.get("production") else None
        decision = self._decision(cycle)
        return {"decision": decision.get("status"), "gates": decision.get("gates"),
                "J_candidate": decision.get("J_candidate"), "J_production": decision.get("J_production"),
                "J_change": (decision["J_candidate"] - decision["J_production"])
                if _num(decision.get("J_candidate")) is not None and _num(decision.get("J_production")) is not None
                else None,
                "terms": obj.get("terms"), "weights": obj.get("weights"),
                "candidate_benchmark": (cand.metrics_json or {}).get("benchmark") if cand else None,
                "independent_validation": (cand.metrics_json or {}).get("validation") if cand else None,
                "production_objective": prod.objective if prod else None,
                "history": lh.compare_to_history(self.db, cycle.id, ["objective.J", "objective.G", "objective.I",
                                                                      "objective.E", "objective.R", "objective.F"])}

    def section_j(self, cycle_id: str) -> dict[str, Any]:
        metrics = lh.cycle_metrics(self.db, cycle_id)
        with self.db.session() as s:
            runs = list(s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle_id)).scalars())
        per_stage = {r.stage: {"seconds": r.compute_seconds, "cpu_seconds": metrics.get(f"stage.{r.stage}.cpu_seconds"),
                               "status": r.status, "work_units": r.work_done} for r in runs}
        tokens = metrics.get("training.tokens")
        seconds = metrics.get("training.seconds")
        return {"per_stage": per_stage, "total_seconds": sum(r.compute_seconds for r in runs),
                "training_tokens": tokens, "training_tokens_per_second": tokens / seconds if tokens and seconds else None,
                "peak_memory_fraction": max((v for k, v in metrics.items() if k == "resources.memory_fraction"),
                                            default=None),
                "process_rss_mb": metrics.get("resources.process_rss_mb"),
                "resources": self.rt.resources.summary(),
                "storage_bytes": da.totals(self.db)}

    def section_k(self, cycle: CycleRow, a: dict[str, Any], c: dict[str, Any], e: dict[str, Any],
                  g: dict[str, Any], h: dict[str, Any], i: dict[str, Any]) -> dict[str, Any]:
        recs: list[dict[str, Any]] = []
        relearn = [d["task"] for d in h["degraded"][:5]]
        for d in h["degraded"][:5]:
            recs.append({"priority": "high", "area": "relearning", "target": d["name"],
                         "action": f"rehearse: retention {d['retention']:.3f} is {d['drop_from_best']:.3f} below its best"})
        weakest = sorted(g["retained"], key=lambda x: x["retention"])[:3]
        for w in weakest:
            if w["retention"] < 0.6:
                recs.append({"priority": "medium", "area": "training", "target": w["name"],
                             "action": f"more training or more data: retention only {w['retention']:.3f}"})
                relearn.append(w["task"])
        decision = i.get("decision")
        gates = i.get("gates") or {}
        if decision == "rejected":
            failed = [k for k, v in gates.items() if not v]
            hint = {"no_task_regression": "increase replay ratio / EWC λ or lower the learning rate",
                    "objective_gain": "the cycle's learning did not improve J; review allocation and data quality",
                    "independent_validation": "candidate failed independent validation; inspect checkpoint and "
                                              "benchmark comparison"}
            for f in failed:
                recs.append({"priority": "high", "area": "promotion", "target": f, "action": hint.get(f, "investigate")})
        with self.db.session() as s:
            open_h = list(s.execute(select(HypothesisRow).where(HypothesisRow.status == "open")
                                    .order_by(HypothesisRow.created_at.desc()).limit(200)).scalars())
        gaps = [x for x in open_h if x.kind == "gap"]
        tests = [x for x in open_h if x.kind != "gap"]
        if tests:
            recs.append({"priority": "medium", "area": "data", "target": f"{len(tests)} open hypotheses",
                         "action": "collect new observations of: " + "; ".join(x.statement[:90] for x in tests[:3])})
        if gaps:
            recs.append({"priority": "low", "area": "knowledge", "target": f"{len(gaps)} knowledge gaps",
                         "action": "acquire sources for: " + "; ".join(x.statement[:90] for x in gaps[:3])})
        if c["contested_this_cycle"]:
            recs.append({"priority": "medium", "area": "knowledge", "target": f"{len(c['contested_this_cycle'])} contested",
                         "action": "resolve contradictions (contested facts are excluded from training until resolved)"})
        for b in e["batches"]:
            if not b["approved"]:
                reasons = b["batch_reasons"] or [f"{k} ({v})" for k, v in b["rejections"].items()]
                recs.append({"priority": "low", "area": "synthetic", "target": b["generator"],
                             "action": "batch rejected by QC: " + ", ".join(map(str, reasons[:3]))})
        for item in a["new_datasets"] + a["new_versions"]:
            if item.get("validation") == "fail":
                recs.append({"priority": "medium", "area": "data quality", "target": item["name"],
                             "action": "validation failed: " + "; ".join(item["issues"][:2])})
        priorities = {"relearn": list(dict.fromkeys(relearn)), "cycle_id": cycle.id, "at": utcnow().isoformat()}
        self.db.set_control(PRIORITIES_KEY, priorities)
        return {"recommendations": recs, "relearning_priorities": priorities["relearn"]}

    # ------------------------------------------------------------------------------------------- build
    def build(self, cycle_id: str, consolidation: dict[str, Any] | None = None) -> dict[str, Any]:
        cycle = self._cycle(cycle_id)
        a = self.section_a(cycle_id)
        b = self.section_b(cycle_id)
        c = self.section_c(cycle_id)
        d = self.section_d(cycle_id, consolidation)
        e = self.section_e(cycle_id)
        f = self.section_f(cycle_id)
        g, h = self.section_g_h(cycle)
        i = self.section_i(cycle)
        j = self.section_j(cycle_id)
        k = self.section_k(cycle, a, c, e, g, h, i)
        report = {"cycle": {"id": cycle.id, "number": cycle.number, "mode": cycle.mode,
                            "planned_start": cycle.planned_start.isoformat(), "planned_end": cycle.planned_end.isoformat(),
                            "config_hash": cycle.config_hash, "seed": cycle.seed},
                  "generated_at": utcnow().isoformat(),
                  "sections": {"A_dataset_changes": a, "B_compression": b, "C_new_relationships": c,
                               "D_new_representations": d, "E_synthetic_data": e, "F_training": f,
                               "G_knowledge_retained": g, "H_forgotten_or_degraded": h,
                               "I_benchmarks": i, "J_computational_costs": j, "K_priorities": k},
                  "history": lh.compare_to_history(self.db, cycle_id, HISTORY_METRICS),
                  "timeline": lh.stage_timeline(self.db, cycle_id)}
        prefix = f"reports/cycle_{cycle.number:04d}"
        text = json.dumps(_clean(report), indent=1, default=str)
        self.store.put(f"{prefix}/report.json", text.encode("utf-8"))
        md = render_markdown(_clean(report))
        self.store.put(f"{prefix}/report.md", md.encode("utf-8"))
        page = render_html(_clean(report), md)
        self.store.put(f"{prefix}/report.html", page.encode("utf-8"))
        summary = {"decision": i.get("decision"), "J": i.get("J_candidate") if i.get("decision") == "production"
                   else i.get("J_production"), "records_added": a["records_added"],
                   "relationships": sum(v["count"] for v in c["by_status"].values()),
                   "synthetic_approved": e["approved"], "degraded": h["n_degraded"],
                   "recommendations": len(k["recommendations"])}
        with self.db.session() as s:
            s.add(ReportRow(id=new_id("rep"), cycle_id=cycle_id, json_key=f"{prefix}/report.json",
                            markdown_key=f"{prefix}/report.md", html_key=f"{prefix}/report.html",
                            summary_json=_clean(summary)))
        self.db.audit("engine", "report.written", cycle_id, key=f"{prefix}/report.json")
        report["keys"] = {"json": f"{prefix}/report.json", "markdown": f"{prefix}/report.md",
                          "html": f"{prefix}/report.html"}
        return report


def _clean(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(k): _clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_clean(v) for v in value]
    if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
        return None
    return value


# ------------------------------------------------------------------------------------------------- rendering

def _table(headers: list[str], rows: list[list[Any]]) -> str:
    if not rows:
        return "_none_\n"
    out = "| " + " | ".join(headers) + " |\n|" + "|".join("---" for _ in headers) + "|\n"
    for r in rows:
        out += "| " + " | ".join(_fmt(v) if not isinstance(v, str) else v.replace("|", "/") for v in r) + " |\n"
    return out


def _delta(entry: dict[str, Any]) -> str:
    ch = entry.get("change_vs_previous")
    if ch is None:
        return "first cycle" if not entry.get("cycles_compared") else "—"
    return f"{'+' if ch >= 0 else ''}{_fmt(ch)}"


def render_markdown(r: dict[str, Any]) -> str:
    s = r["sections"]
    c = r["cycle"]
    lines = [f"# GENII-CONTINUAL daily intelligence report — cycle {c['number']}",
             f"Cycle `{c['id']}` ({c['mode']}), planned {c['planned_start']} → {c['planned_end']}. "
             f"Config `{c['config_hash']}`, seed {c['seed']}. Generated {r['generated_at']}.", ""]
    lines.append("## Cycle timeline")
    lines.append(_table(["stage", "status", "seconds", "work units", "error"],
                        [[t["stage"], t["status"], t["compute_seconds"], t["work_done"], t["error"] or ""]
                         for t in r["timeline"]]))
    a = s["A_dataset_changes"]
    lines += ["## A. Dataset changes",
              f"{len(a['new_datasets'])} new datasets, {len(a['new_versions'])} new versions; "
              f"{_fmt(a['records_added'])} records added, {_fmt(a['records_removed'])} removed, "
              f"{human_bytes(a['bytes_ingested'])} ingested. Totals: {a['totals']['datasets']} datasets, "
              f"{_fmt(a['totals']['records_current'])} current records, {human_bytes(a['totals']['dataset_bytes'])}.", ""]
    lines.append(_table(["dataset", "version", "records", "new", "removed", "validation", "schema change"],
                        [[x["name"], x["version"], x["records"], x["new_records"], x["removed_records"],
                          x.get("validation") or "",
                          ", ".join(f"{k}: {v}" for k, v in (x.get("schema_changes") or {}).items() if v) or ""]
                         for x in a["new_datasets"] + a["new_versions"]]))
    b = s["B_compression"]
    st = b["storage"]
    lines += ["## B. Compression statistics",
              f"Lossless ratio {_fmt(st.get('lossless_ratio'), 2)}×, selected representations "
              f"{_fmt(st.get('representation_ratio'), 2)}× ({human_bytes(st['dataset_bytes'])} → "
              f"{human_bytes(st['selected_representation_bytes'])}). The lossless archive is always kept.", ""]
    lines.append(_table(["method", "versions", "ratio", "reconstruction err", "semantic retention", "retrieval",
                         "downstream"],
                        [[m["method"], m["versions"], m["ratio"], m["reconstruction_error"], m["semantic_retention"],
                          m["retrieval_accuracy"], m["downstream_score"]] for m in b["by_method"]]))
    cc = s["C_new_relationships"]
    lines += ["## C. Newly discovered relationships", cc["classification_note"] + ".", ""]
    for status, grp in cc["by_status"].items():
        lines.append(f"**{status}** — {grp['count']}")
        lines.append(_table(["subject", "relation", "object", "strength", "p", "confidence"],
                            [[x["subject"], x["relation"], x["object"], x["strength"], x["p_value"], x["confidence"]]
                             for x in grp["examples"]]))
    lines.append(f"Hypotheses created: {cc['hypotheses_created_count']}; resolved this cycle: "
                 f"{len(cc['hypotheses_resolved'])}.")
    lines += [f"- [{h['status']}] {h['statement']}" for h in cc["hypotheses_resolved"][:10]]
    if cc["contested_this_cycle"]:
        lines.append("Contested this cycle: " + "; ".join(f"{x['subject']} {x['attribute']} = {x['value']}"
                                                          for x in cc["contested_this_cycle"][:10]))
    lines.append("")
    d = s["D_new_representations"]
    lines += ["## D. New knowledge representations",
              f"{d['new_nodes']} new graph nodes ({', '.join(f'{k}: {v}' for k, v in d['new_by_concept'].items())}), "
              f"{d['updated_nodes']} updated. Graph: {d['kg']['nodes']} nodes, {d['kg']['edges']} edges, "
              f"{d['kg']['claims']} claims. Memory entries indexed: {_fmt(d['memory_indexed'])}; facts: "
              f"{_fmt(d['facts_indexed'])}.", ""]
    if d.get("memory_tiers"):
        lines.append(_table(["tier", "summary"], [[k, json.dumps(v)[:140]] for k, v in d["memory_tiers"].items()]))
    e = s["E_synthetic_data"]
    lines += ["## E. Synthetic data generated",
              f"{_fmt(e['generated'])} generated, {_fmt(e['approved'])} approved, {e['rejected_batches']} batches "
              f"rejected. {e['label']}.", ""]
    lines.append(_table(["generator", "generated", "approved", "batch rejection reasons"],
                        [[x["generator"], x["generated"], x["approved"], ", ".join(map(str, x["batch_reasons"]))]
                         for x in e["batches"]]))
    f = s["F_training"]
    lines += ["## F. Training completed", f"Status: {f['status']}. Tasks trained: "
              + (", ".join(t["name"] for t in f["tasks_trained"]) or "none") + ".", ""]
    lines.append(_table(["task", "steps", "first loss", "last loss", "examples", "replayed", "synthetic", "stopped"],
                        [[x["task"], x["steps"], x["loss_first"], x["loss_last"], x["examples"], x["replayed"],
                          x["synthetic"], x["stopped"]] for x in f["per_task"]]))
    rl = f["relearning"]
    lines.append(f"Relearning: {rl['status']}; targets "
                 + (", ".join(f"{t['name']} ({t['steps']} steps, {t['reason']})" for t in rl["targets"]) or "none")
                 + ".")
    lines.append(_table(["model version", "kind", "status", "parameters updated", "steps"],
                        [[m["id"], m["kind"], m["status"], m["parameters_updated"], m["steps"]]
                         for m in f["model_versions"]]))
    g = s["G_knowledge_retained"]
    lines += ["## G. Previous knowledge retained",
              f"Decision: **{g['decision']}**; model in production `{g['model_in_production']}`. "
              f"{g['n_retained']} previously learned tasks retained within 0.01 of their best; mean retention "
              f"{_fmt(g['mean_retention'])}.", ""]
    lines.append(_table(["previously learned task", "retention", "best ever", "candidate", "production"],
                        [[x["name"], x["retention"], x["best_ever"], x["candidate"], x["production"]]
                         for x in g["retained"]]))
    lines.append(_table(["learned this cycle", "retention (train sample)", "holdout"],
                        [[x["name"], x["retention"], x["holdout"]] for x in g["learned_this_cycle"]]))
    h = s["H_forgotten_or_degraded"]
    lines += ["## H. Forgotten or degraded", h["note"] + ".", ""]
    lines.append(_table(["task", "retention", "best ever", "drop"],
                        [[x["name"], x["retention"], x["best_ever"], x["drop_from_best"]] for x in h["degraded"]]))
    if h["candidate_regressions_blocking"]:
        lines.append("Candidate regressions that blocked promotion: " + ", ".join(
            f"{x['task_id']} (−{_fmt(x['drop'])})" for x in h["candidate_regressions_blocking"]))
    i = s["I_benchmarks"]
    lines += ["## I. Benchmark improvements or regressions",
              f"J candidate {_fmt(i['J_candidate'])} vs production {_fmt(i['J_production'])} "
              f"(change {_fmt(i['J_change'])}); gates: "
              + (", ".join(f"{k}={'pass' if v else 'FAIL'}" for k, v in (i["gates"] or {}).items()) or "—") + ".", ""]
    lines.append(_table(["objective term", "this cycle", "previous", "change", "best earlier"],
                        [[k, v["current"], v["previous"], _delta(v), v["best_earlier"]] for k, v in i["history"].items()]))
    val = i.get("independent_validation") or {}
    if val:
        comp = val.get("comparison", {})
        lines.append(f"Independent validation: {'passed' if val.get('passed') else 'failed'}; checkpoint hash "
                     f"{'verified' if val.get('checkpoint_hash_ok') else 'MISMATCH'}; {val.get('n_items')} items, "
                     f"mean difference {_fmt(comp.get('mean_difference'))}, Wilcoxon p {_fmt(comp.get('wilcoxon_p'))}.")
    j = s["J_computational_costs"]
    lines += ["", "## J. Computational costs",
              f"Total stage time {_fmt(j['total_seconds'], 1)} s; training throughput "
              f"{_fmt(j['training_tokens_per_second'], 1)} tokens/s; process RSS {_fmt(j['process_rss_mb'], 1)} MB.", ""]
    lines.append(_table(["stage", "seconds", "CPU seconds", "work units", "status"],
                        [[k, v["seconds"], v["cpu_seconds"], v["work_units"], v["status"]]
                         for k, v in j["per_stage"].items()]))
    k = s["K_priorities"]
    lines += ["## K. Recommended learning priorities for the next cycle", ""]
    lines += [f"- **{x['priority']}** · {x['area']} · {x['target']}: {x['action']}" for x in k["recommendations"]] \
        or ["- no specific priorities: all tasks retained, no open issues"]
    lines += ["", "## Historical comparison", ""]
    lines.append(_table(["metric", "this cycle", "previous", "change", "mean earlier", "best earlier"],
                        [[m, v["current"], v["previous"], _delta(v), v["mean_earlier"], v["best_earlier"]]
                         for m, v in r["history"].items() if v["current"] is not None]))
    return "\n".join(lines) + "\n"


def render_html(r: dict[str, Any], markdown_text: str) -> str:
    """A self-contained HTML rendering of the Markdown report in the research-terminal palette."""
    body = []
    in_table = False
    for line in markdown_text.splitlines():
        if line.startswith("|"):
            cells = [html.escape(x.strip()) for x in line.strip("|").split("|")]
            if set("".join(cells)) <= set("-"):
                continue
            if not in_table:
                body.append("<table>")
                in_table = True
                body.append("<tr>" + "".join(f"<th>{x}</th>" for x in cells) + "</tr>")
            else:
                body.append("<tr>" + "".join(f"<td>{x}</td>" for x in cells) + "</tr>")
            continue
        if in_table:
            body.append("</table>")
            in_table = False
        esc = html.escape(line)
        esc = _inline(esc)
        if line.startswith("# "):
            body.append(f"<h1>{esc[2:]}</h1>")
        elif line.startswith("## "):
            body.append(f"<h2>{esc[3:]}</h2>")
        elif line.startswith("- "):
            body.append(f"<div class='li'>{esc[2:]}</div>")
        elif line.strip():
            body.append(f"<p>{esc}</p>")
    if in_table:
        body.append("</table>")
    title = html.escape(f"GENII-CONTINUAL report — cycle {r['cycle']['number']}")
    return f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><title>{title}</title>
<style>
body{{background:#0b1220;color:#e6e9ef;font:13px/1.5 "JetBrains Mono",Menlo,Consolas,monospace;margin:0;padding:24px 40px}}
h1{{font-size:18px;color:#fff;border-bottom:1px solid #2a3344;padding-bottom:8px}}
h2{{font-size:14px;color:#8fb0d9;margin-top:28px;text-transform:uppercase;letter-spacing:.06em}}
table{{border-collapse:collapse;margin:8px 0 16px;background:#141b29}}
th,td{{border:1px solid #2a3344;padding:3px 8px;text-align:left;vertical-align:top}}
th{{background:#1c2536;color:#aab4c4;font-weight:600}}
strong{{color:#e0b25a}} code{{color:#8fb0d9}} .li{{margin:2px 0 2px 12px}} .li:before{{content:"› ";color:#e0b25a}}
</style></head><body>{''.join(body)}</body></html>"""


def _inline(text: str) -> str:
    import re

    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"`(.+?)`", r"<code>\1</code>", text)
    text = re.sub(r"\b_none_\b", "<em>none</em>", text)
    return text
