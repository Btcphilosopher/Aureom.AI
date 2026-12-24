"""GENII-CONTINUAL command line.

    genii-continual init                       create the workspace and database, verify the toolchain
    genii-continual run [--cycles N]           run the 24-hour cycle (mode and time scale from config or flags)
    genii-continual experiment [--cycles 3]    automated continual-learning experiment over the sample arrivals
    genii-continual stage <name>               run one stage now, in the current (or a new) cycle
    genii-continual status                     scheduler, cycle, model and memory status
    genii-continual pause | resume             pause/resume the running scheduler (from any process)
    genii-continual approve|reject <version>   operator decision on a candidate (manual promotion mode)
    genii-continual rollback <version>         restore an earlier accepted model version
    genii-continual report [--cycle N]         print a daily report (markdown, json or html)
    genii-continual history [--version ID]     model lineage, or the reconstructed learning history of a version
    genii-continual search <query>             retrieve from semantic memory (with --entity/--source/--since ...)
    genii-continual verify                     verify audit chain, checkpoints and archive integrity
    genii-continual serve                      start the telemetry and control API (used by the dashboard)
"""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import time
from pathlib import Path
from typing import Any

from .common.config import STAGE_ORDER, load_settings
from .common.logging import configure, get_logger

log = get_logger("main")


def _runtime(args: argparse.Namespace, **overrides: Any) -> Any:
    from .core.runtime import Runtime

    over: dict[str, Any] = {}
    if getattr(args, "workspace", None):
        over["workspace"] = args.workspace
    for key, value in overrides.items():
        if value is not None:
            cur = over
            parts = key.split(".")
            for p in parts[:-1]:
                cur = cur.setdefault(p, {})
            cur[parts[-1]] = value
    settings = load_settings(getattr(args, "config", None), overrides=over or None)
    configure(getattr(args, "log_level", "INFO"))
    return Runtime(settings)


def _print(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


# ------------------------------------------------------------------------------------------------- commands

def cmd_init(args: argparse.Namespace) -> int:
    rt = _runtime(args)
    info = rt.describe()
    rt.db.audit(args.actor, "workspace.init", str(rt.settings.workspace_path))
    from .core.model_state import ModelState

    info["baseline_model"] = ModelState(rt).ensure_baseline()
    _print(info)
    return 0


def _scheduler(args: argparse.Namespace) -> Any:
    from .core.cycle_scheduler import CycleScheduler

    rt = _runtime(args, **{"cycle.mode": getattr(args, "mode", None), "cycle.time_scale": getattr(args, "time_scale", None)})
    return rt, CycleScheduler(rt)


def cmd_run(args: argparse.Namespace) -> int:
    rt, scheduler = _scheduler(args)
    import signal

    def stop(*_: Any) -> None:
        log.info("stop requested; finishing the current checkpoint")
        scheduler.request_stop()

    signal.signal(signal.SIGINT, stop)
    signal.signal(signal.SIGTERM, stop)
    results = scheduler.run(args.cycles)
    _print(results)
    return 0


def _copy_arrivals(src: Path, inbox: Path) -> list[str]:
    copied = []
    for path in sorted(src.rglob("*")):
        if path.is_file():
            target = inbox / path.relative_to(src)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, target)
            copied.append(str(path.relative_to(src)))
    return copied


def cmd_experiment(args: argparse.Namespace) -> int:
    """An automated continual-learning experiment: before cycle k, the files in ``<arrivals>/cycle_k`` arrive in the
    inbox (new datasets, new versions of old ones, contradicting sources...). The scheduler runs every stage of
    every cycle without intervention; at the end an experiment summary compares the cycles."""
    rt, scheduler = _scheduler(args)
    arrivals = Path(args.arrivals).resolve()
    if not arrivals.exists():
        from importlib import util

        gen = Path(__file__).resolve().parent.parent / "samples" / "generate_samples.py"
        if gen.exists():
            spec = util.spec_from_file_location("generate_samples", gen)
            mod = util.module_from_spec(spec)
            spec.loader.exec_module(mod)  # type: ignore[union-attr]
            mod.main()
    inbox = Path(next(s.path for s in rt.settings.sources if s.kind == "directory"))
    inbox.mkdir(parents=True, exist_ok=True)
    log_rows: list[dict[str, Any]] = []
    started = time.time()

    def before_cycle(k: int) -> None:
        folder = arrivals / f"cycle_{k}"
        files = _copy_arrivals(folder, inbox) if folder.exists() else []
        log.info("cycle %d: %d files arrived", k, len(files))
        log_rows.append({"cycle": k, "arrived": files})

    results = scheduler.run(args.cycles, before_cycle=before_cycle)
    summary = experiment_summary(rt, results, log_rows, time.time() - started)
    key = f"experiments/experiment_{int(started)}.json"
    rt.store.put(key, json.dumps(summary, indent=1, default=str).encode("utf-8"))
    out = Path(rt.settings.workspace_path) / "experiment_summary.md"
    out.write_text(render_experiment(summary), encoding="utf-8")
    print(render_experiment(summary))
    print(f"\nsummary written to {out} and {key}")
    return 0 if all(r["status"] != "stopped" for r in results) else 1


def experiment_summary(rt: Any, results: list[dict[str, Any]], arrivals: list[dict[str, Any]],
                       seconds: float) -> dict[str, Any]:
    from .reporting import learning_history as lh

    rows = []
    for r in results:
        m = lh.cycle_metrics(rt.db, r["cycle_id"])
        with rt.db.session() as s:
            from .infrastructure.database import CycleRow

            cyc = s.get(CycleRow, r["cycle_id"])
            decision = (cyc.objective_json or {}).get("decision", {}) if cyc else {}
        rows.append({"cycle": r["number"], "status": r["status"], "stages": r["stages"],
                     "records_new": m.get("ingestion.records_new"), "compression_ratio": m.get("compression.ratio_lossless"),
                     "kg_nodes": m.get("kg.nodes"), "kg_edges": m.get("kg.edges"), "contested": m.get("kg.contested"),
                     "training_steps": m.get("training.steps"), "relearning_steps": m.get("relearning.steps"),
                     "synthetic_approved": m.get("synthetic.approved"), "J": m.get("objective.J"),
                     "J_candidate": m.get("objective.J_candidate"), "retention_I": m.get("objective.I"),
                     "holdout_G": m.get("objective.G"), "retrieval_R": m.get("objective.R"),
                     "benchmark_E": m.get("objective.E"), "forgetting_F": m.get("objective.F"),
                     "avg_accuracy": m.get("learning.average_accuracy"), "bwt": m.get("learning.backward_transfer"),
                     "decision": decision.get("status"), "gates": decision.get("gates")})
    production = rt.checkpoints.production()
    history = lh.reconstruct(rt.db, rt.store, production.id) if production else None
    ok, n = rt.db.verify_audit_chain()
    return {"cycles": rows, "arrivals": arrivals, "seconds": seconds, "production_model": production.id if production else None,
            "learning_history_steps": history["length"] if history else 0,
            "checkpoints_verified": history["all_checkpoints_verified"] if history else None,
            "audit_chain_ok": ok, "audit_events": n, "lineage": lh.model_lineage(rt.db)}


def render_experiment(s: dict[str, Any]) -> str:
    def f(v: Any, d: int = 4) -> str:
        if v is None:
            return "—"
        if isinstance(v, float):
            return f"{v:.{d}f}"
        return str(v)

    lines = ["# GENII-CONTINUAL continual-learning experiment", "",
             f"{len(s['cycles'])} cycles in {s['seconds']:.1f} s wall time. Production model: `{s['production_model']}`; "
             f"learning history reconstructable over {s['learning_history_steps']} steps (checkpoints verified: "
             f"{s['checkpoints_verified']}); audit chain intact: {s['audit_chain_ok']} ({s['audit_events']} events).", "",
             "| cycle | status | new records | KG nodes/edges | contested | train steps | relearn steps | synthetic | "
             "I retention | G holdout | R retrieval | E bench | F forgetting | J | decision |",
             "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in s["cycles"]:
        lines.append(f"| {r['cycle']} | {r['status']} | {f(r['records_new'], 0)} | {f(r['kg_nodes'], 0)}/{f(r['kg_edges'], 0)} | "
                     f"{f(r['contested'], 0)} | {f(r['training_steps'], 0)} | {f(r['relearning_steps'], 0)} | "
                     f"{f(r['synthetic_approved'], 0)} | {f(r['retention_I'])} | {f(r['holdout_G'])} | "
                     f"{f(r['retrieval_R'])} | {f(r['benchmark_E'])} | {f(r['forgetting_F'])} | {f(r['J'])} | "
                     f"{r['decision']} |")
    lines += ["", "Model lineage:", ""]
    for m in s["lineage"]:
        lines.append(f"- `{m['id']}` {m['kind']} ← `{m['parent']}` · {m['status']} · J={f(m['objective'])} · "
                     f"tasks={len(m['tasks'] or [])}")
    return "\n".join(lines) + "\n"


def cmd_stage(args: argparse.Namespace) -> int:
    from .core.cycle_scheduler import CycleScheduler

    rt = _runtime(args)
    scheduler = CycleScheduler(rt, mode="continuous")
    resumed = scheduler._resumable_cycle()
    cycle, plans = resumed if resumed else scheduler._new_cycle()
    plan = next(p for p in plans if p.stage == args.name)
    status = scheduler._run_stage(cycle, plan)
    from sqlalchemy import select

    from .infrastructure.database import StageRunRow

    with rt.db.session() as s:
        run = s.execute(select(StageRunRow).where(StageRunRow.cycle_id == cycle.id,
                                                  StageRunRow.stage == args.name)).scalars().first()
        _print({"cycle": cycle.number, "stage": args.name, "status": status, "error": run.error,
                "result": run.result_json})
    return 0 if status == "completed" else 1


def cmd_status(args: argparse.Namespace) -> int:
    from .api.routes import status_payload

    rt = _runtime(args)
    _print(status_payload(rt))
    return 0


def cmd_pause(args: argparse.Namespace) -> int:
    from .core.cycle_scheduler import CycleScheduler

    CycleScheduler(_runtime(args)).pause(args.actor, args.reason)
    print("pause requested")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    from .core.cycle_scheduler import CycleScheduler

    CycleScheduler(_runtime(args)).resume(args.actor)
    print("resume requested")
    return 0


def cmd_decide(args: argparse.Namespace) -> int:
    from .core.learning_controller import LearningController

    rt = _runtime(args)
    controller = LearningController(rt)
    if args.command == "approve":
        controller.approve(args.version, args.actor)
    elif args.command == "reject":
        controller.reject(args.version, args.actor, args.reason)
    else:
        controller.rollback(args.version, args.actor)
    print(f"{args.command}: {args.version}")
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from .infrastructure.database import CycleRow, ReportRow

    rt = _runtime(args)
    with rt.db.session() as s:
        q = select(ReportRow).order_by(ReportRow.created_at.desc())
        if args.cycle:
            cyc = s.execute(select(CycleRow).where(CycleRow.number == args.cycle)).scalars().first()
            if cyc is None:
                print(f"no cycle {args.cycle}", file=sys.stderr)
                return 1
            q = q.where(ReportRow.cycle_id == cyc.id)
        row = s.execute(q).scalars().first()
    if row is None:
        print("no report yet", file=sys.stderr)
        return 1
    key = {"markdown": row.markdown_key, "json": row.json_key, "html": row.html_key}[args.format]
    sys.stdout.write(rt.store.get(key).decode("utf-8"))
    return 0


def cmd_history(args: argparse.Namespace) -> int:
    from .reporting import learning_history as lh

    rt = _runtime(args)
    if args.version:
        _print(lh.reconstruct(rt.db, rt.store, args.version))
    else:
        _print(lh.model_lineage(rt.db))
    return 0


def cmd_search(args: argparse.Namespace) -> int:
    rt = _runtime(args)
    hits = rt.semantic_memory.retrieve(args.query, k=args.k, entity=args.entity, source=args.source,
                                       subject=args.subject, date_from=args.since, date_to=args.until, kind=args.kind)
    _print(hits)
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    from sqlalchemy import select

    from .common.hashing import sha256_bytes
    from .infrastructure.database import DatasetVersionRow, ModelVersionRow
    from .memory.raw_memory import RawArchive

    rt = _runtime(args)
    ok, n = rt.db.verify_audit_chain()
    report: dict[str, Any] = {"audit_chain": {"ok": ok, "events": n}, "checkpoints": {}, "archives": {}}
    with rt.db.session() as s:
        models = list(s.execute(select(ModelVersionRow)).scalars())
        versions = list(s.execute(select(DatasetVersionRow)).scalars())
    bad = [m.id for m in models if m.checkpoint_key and (not rt.store.exists(m.checkpoint_key) or sha256_bytes(
        rt.store.get(m.checkpoint_key)) != m.provenance_json.get("checkpoint_sha256"))]
    report["checkpoints"] = {"checked": len(models), "failed": bad}
    archive = RawArchive(rt.store)
    failed = []
    checked = 0
    for v in versions:
        if not v.archive_manifest_key:
            continue
        checked += 1
        try:
            data = archive.restore(v.archive_manifest_key)
            expected = v.provenance_json.get("sha256")
            if expected and sha256_bytes(data) != expected:
                failed.append(v.id)
        except Exception as exc:  # noqa: BLE001
            failed.append(f"{v.id}: {exc}")
    report["archives"] = {"checked": checked, "failed": failed}
    _print(report)
    return 0 if ok and not bad and not failed else 1


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from .api.routes import create_app

    rt = _runtime(args)
    app = create_app(rt, with_scheduler=args.with_scheduler)
    uvicorn.run(app, host=args.host or rt.settings.api.host, port=args.port or rt.settings.api.port,
                log_level="info")
    return 0


# ------------------------------------------------------------------------------------------------- parser

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="genii-continual", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", help="path to config.yaml (default: packaged config or $GENII_CONTINUAL_CONFIG)")
    p.add_argument("--workspace", help="workspace directory (overrides config)")
    p.add_argument("--actor", default="operator", help="name recorded in the audit log")
    p.add_argument("--log-level", default="INFO")
    sub = p.add_subparsers(dest="command", required=True)
    sub.add_parser("init").set_defaults(func=cmd_init)
    for name, func in (("run", cmd_run), ("experiment", cmd_experiment)):
        sp = sub.add_parser(name)
        sp.add_argument("--cycles", type=int, default=None if name == "run" else 3)
        sp.add_argument("--mode", choices=["realtime", "accelerated", "continuous"],
                        default=None if name == "run" else "accelerated")
        sp.add_argument("--time-scale", type=float, default=None if name == "run" else 1440.0,
                        help="accelerated mode: virtual seconds per real second (1440 → a 24 h cycle in 60 s)")
        if name == "experiment":
            sp.add_argument("--arrivals", default=str(Path(__file__).resolve().parent.parent / "samples" / "arrivals"))
        sp.set_defaults(func=func)
    sp = sub.add_parser("stage")
    sp.add_argument("name", choices=list(STAGE_ORDER))
    sp.set_defaults(func=cmd_stage)
    sub.add_parser("status").set_defaults(func=cmd_status)
    sp = sub.add_parser("pause")
    sp.add_argument("--reason", default="")
    sp.set_defaults(func=cmd_pause)
    sub.add_parser("resume").set_defaults(func=cmd_resume)
    for name in ("approve", "reject", "rollback"):
        sp = sub.add_parser(name)
        sp.add_argument("version")
        sp.add_argument("--reason", default="")
        sp.set_defaults(func=cmd_decide)
    sp = sub.add_parser("report")
    sp.add_argument("--cycle", type=int)
    sp.add_argument("--format", choices=["markdown", "json", "html"], default="markdown")
    sp.set_defaults(func=cmd_report)
    sp = sub.add_parser("history")
    sp.add_argument("--version")
    sp.set_defaults(func=cmd_history)
    sp = sub.add_parser("search")
    sp.add_argument("query")
    sp.add_argument("-k", type=int, default=10)
    sp.add_argument("--entity")
    sp.add_argument("--source")
    sp.add_argument("--subject")
    sp.add_argument("--kind", choices=["record", "concept", "fact"])
    sp.add_argument("--since")
    sp.add_argument("--until")
    sp.set_defaults(func=cmd_search)
    sub.add_parser("verify").set_defaults(func=cmd_verify)
    sp = sub.add_parser("serve")
    sp.add_argument("--host")
    sp.add_argument("--port", type=int)
    sp.add_argument("--with-scheduler", action="store_true", help="also run the cycle scheduler in this process")
    sp.set_defaults(func=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return int(args.func(args) or 0)


if __name__ == "__main__":
    raise SystemExit(main())
