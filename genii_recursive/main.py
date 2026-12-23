"""The command line of GENII-RECURSIVE INTELLIGENCE.

genii-recursive doctor                      what works here and what is missing
genii-recursive solve "How many ..."        solve one problem and show every cycle
genii-recursive serve                       the API for the dashboard
genii-recursive worker                      carry out jobs of the Rust broker
genii-recursive bench NAME                  compare single-pass reasoning with recursion
genii-recursive report FOLDER               the figures of a benchmark
genii-recursive learn FOLDER                use what a benchmark measured: confidence, strategies, value of cycles
"""

from __future__ import annotations

import argparse
import asyncio
import json
import shutil
import sys
from pathlib import Path
from typing import Any

if __package__ in (None, ""):  # started as `python main.py`
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "genii_recursive"

from genii_recursive.core.config import Settings, load_settings
from genii_recursive.infrastructure.events import Event

LEARNED = ["correctness.json", "strategies.json", "cycles.json"]


def main(arguments: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="genii-recursive", description="Recursive reasoning around a language model.")
    parser.add_argument("--config", help="settings file; else $GENII_RECURSIVE_CONFIG or the config.yaml of the package")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="check models, sandbox, memory and scheduler")

    solve = commands.add_parser("solve", help="solve one problem")
    solve.add_argument("text", help="the problem, or a JSON file such as those in examples/")
    solve.add_argument("--domain", choices=["mathematics", "programming", "science", "analytical"])
    solve.add_argument("--profile", choices=["single", "recursive", "parallel", "full"], default="full")
    solve.add_argument("--max-iterations", type=int)
    solve.add_argument("--json", action="store_true", help="print the whole record of the run")
    solve.add_argument("--no-memory", action="store_true", help="neither use nor add to memory")

    serve = commands.add_parser("serve", help="start the API")
    serve.add_argument("--host")
    serve.add_argument("--port", type=int)
    commands.add_parser("worker", help="work for the broker named in the settings")

    bench = commands.add_parser("bench", help="compare the systems A to E")
    bench.add_argument("name", help="results go to results/NAME, or to a folder if it contains a slash")
    bench.add_argument("--train", type=int, default=7, help="training problems per domain (default 7)")
    bench.add_argument("--test", type=int, default=10, help="test problems per domain (default 10)")
    bench.add_argument("--systems", help="a comma-separated part of single,multi_pass,vote,recursive,parallel,full")
    bench.add_argument("--cycles", type=int, default=3)
    bench.add_argument("--max-tokens", type=int, default=14_000, help="limit for one problem and system")
    bench.add_argument("--parallel", type=int, default=12, help="problems worked on side by side")
    bench.add_argument("--latency", type=int, default=0, metavar="N", help="also time N problems per domain, one at a time")
    bench.add_argument("--seed", type=int, default=2026)
    for name, text in (("report", "print the figures of a benchmark"), ("learn", "use what a benchmark measured from now on")):
        commands.add_parser(name, help=text).add_argument("folder", type=Path)

    options = parser.parse_args(arguments)
    try:
        settings = load_settings(options.config)
        return _COMMANDS[options.command](settings, options)
    except (ValueError, OSError, RuntimeError) as error:
        print(f"{error}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130


def _solve(settings: Settings, options: argparse.Namespace) -> int:
    from genii_recursive.api.routes import build_engine
    from genii_recursive.api.schemas import RunRequest
    from genii_recursive.evaluation.benchmarks import profile_of
    from genii_recursive.meta.strategy_selector import StrategySelector

    fields: dict[str, Any] = {"text": options.text}
    if options.text.endswith(".json"):
        given = json.loads(Path(options.text).read_text(encoding="utf-8"))
        fields = {k: v for k, v in given.items() if k in RunRequest.model_fields}
    if options.domain:
        fields["domain"] = options.domain
    problem = RunRequest.model_validate(fields).problem()
    settings.memory.enabled = settings.memory.enabled and not options.no_memory

    def show(event: Event) -> None:
        if line := _line(event):
            print(line, file=sys.stderr, flush=True)

    async def run() -> int:
        engine = build_engine(settings)
        try:
            cycles = settings.recursion.max_iterations if options.max_iterations is None else options.max_iterations
            state = engine.representer.read(problem)
            names = [s.name for s in StrategySelector(learned=False).choose(state, settings.recursion.max_branches)]
            record = await engine.solve(problem, profile=profile_of(options.profile, cycles, names), listener=show)
        finally:
            await engine.close()
        if options.json:
            print(record.model_dump_json(indent=2))
        elif record.synthesis:
            _print_synthesis(record)
        else:
            print(record.detail, file=sys.stderr)
        return 0 if record.status == "finished" and record.synthesis and record.synthesis.answer is not None else 1

    return asyncio.run(run())


def _line(event: Event) -> str | None:
    """One line for the events a person wants to follow."""
    data = event.data
    match event.kind:
        case "planned":
            return f"plan        {', '.join(data['strategies'])}"
        case "decomposed":
            return f"parts       {'; '.join(c['title'] for c in data['children'])}"
        case "memory_recalled":
            return f"memory      {len(data['sources'])} similar problems"
        case "iteration":
            kept = "" if data["base"] is None else ", kept" if data["accepted"] else ", refused"
            answer = (data["answer"] or data["problem"] or "no answer").splitlines()[0][:50]
            return f"cycle {data['index']}     {answer}  [{data['verdict']}{kept}]  quality {data['quality']['total']:.2f}"
        case "criticised":
            found = [i for i in data["issues"] if i["status"] != "dismissed"]
            return "".join(f"critic      {i['severity']}: {i['statement'][:100]}\n" for i in found).rstrip() or "critic      no fault found"
        case "recursion_stopped" | "node_stopped":
            return f"stop        {data['detail']}"
        case "run_failed":
            return f"failed      {data['detail']}"
    return None


def _print_synthesis(record: Any) -> None:
    synthesis = record.synthesis
    print(f"\n{synthesis.answer}\n" if synthesis.answer is not None else "\nNo answer was found.\n")
    kind = "calibrated" if synthesis.calibrated else "not calibrated"
    print(f"{synthesis.verdict.value}, confidence {synthesis.confidence:.0%} ({kind})")
    for claim in synthesis.claims:
        print(f"  {claim.status:10} {claim.statement}: {claim.evidence}")
    for line in synthesis.uncertainties:
        print(f"  {'unknown':10} {line}")
    usage = record.usage
    print(f"{usage.model_calls} model calls, {usage.tokens} tokens, {usage.tool_runs} tool runs, {record.seconds:.1f} s")


def _serve(settings: Settings, options: argparse.Namespace) -> int:
    import uvicorn

    from genii_recursive.api.routes import create_app

    settings.api.host = options.host or settings.api.host
    settings.api.port = options.port or settings.api.port
    uvicorn.run(create_app(settings), host=settings.api.host, port=settings.api.port, log_level="warning")
    return 0


def _worker(settings: Settings, _: argparse.Namespace) -> int:
    from genii_recursive.infrastructure.task_scheduler import work

    print(f"working for the broker at {settings.scheduler.broker_address}")
    asyncio.run(work(settings))
    return 0


def _bench(settings: Settings, options: argparse.Namespace) -> int:
    from genii_recursive.evaluation.benchmarks import SYSTEMS, run_benchmark
    from genii_recursive.evaluation.performance_metrics import as_text

    folder = Path(options.name) if "/" in options.name else Path(__file__).parent / "results" / options.name
    systems = options.systems.split(",") if options.systems else SYSTEMS
    if unknown := set(systems) - set(SYSTEMS):
        raise ValueError(f"Unknown systems: {', '.join(sorted(unknown))}. There are {', '.join(SYSTEMS)}")
    settings.scheduler.model_concurrency = max(settings.scheduler.model_concurrency, options.parallel)
    path = asyncio.run(
        run_benchmark(
            settings, folder, train=options.train, test=options.test, systems=systems, seed=options.seed, cycles=options.cycles,
            max_tokens=options.max_tokens, parallel=options.parallel, latency=options.latency,
            report=lambda line: print(line, file=sys.stderr, flush=True),
        )
    )  # fmt: skip
    print(as_text(json.loads(path.read_text())))
    return 0


def _report(_: Settings, options: argparse.Namespace) -> int:
    from genii_recursive.evaluation.performance_metrics import as_text, write_tables

    if (options.folder / "test.jsonl").exists():
        write_tables(options.folder)
    print(as_text(json.loads((options.folder / "summary.json").read_text())))
    script = Path(__file__).parent / "r" / "analyse.R"
    if shutil.which("Rscript"):
        import subprocess

        return subprocess.run(["Rscript", str(script), str(options.folder)], check=False).returncode
    print("R is not installed, so the statistical analysis is left out.", file=sys.stderr)
    return 0


def _learn(settings: Settings, options: argparse.Namespace) -> int:
    source = options.folder / "state"
    missing = [name for name in LEARNED if not (source / name).exists()]
    if missing:
        raise FileNotFoundError(f"{source} has no {missing[0]}. Run the benchmark with training problems first")
    settings.state_path.mkdir(parents=True, exist_ok=True)
    for name in LEARNED:
        target = settings.state_path / name
        if target.exists():
            shutil.copy2(target, target.with_suffix(".previous.json"))
        shutil.copy2(source / name, target)
    print(f"The results of {options.folder} are used from now on. What was there before is kept as *.previous.json")
    return 0


def _doctor(settings: Settings, _: argparse.Namespace) -> int:
    from genii_recursive.api.routes import build_engine

    async def look() -> int:
        faults = 0

        def tell(name: str, problem: str | None, fine: str) -> None:
            nonlocal faults
            faults += problem is not None
            print(f"{'ok     ' if problem is None else 'MISSING'}  {name:12} {problem or fine}")

        try:
            engine = build_engine(settings)
        except Exception as error:
            tell("memory", str(error).splitlines()[0], "")
            return 1
        try:
            for name, problem in (await engine.models.check()).items():
                tell("model", f"{name}: {problem}" if problem else None, name)
            if not engine.models.independent("generator", "verifier"):
                print("note     verifier     it is the same model as the generator, so its agreement counts for half")
            backend = await engine.services.sandbox.backend()
            tell("sandbox", engine.services.sandbox.reason if backend == "none" else None, backend)
            tell("memory", None, engine.memory.engine.dialect.name if engine.memory else "off")  # type: ignore[attr-defined]
            tell("scheduler", None, settings.scheduler.backend)
            if settings.scheduler.backend == "broker":
                try:
                    stats = await engine.scheduler.stats()  # type: ignore[attr-defined]
                    tell("broker", None if stats["workers"] else "it has no workers", f"{stats['workers']} workers")
                except OSError as error:
                    tell("broker", str(error), "")
            print(f"note     confidence   {engine.correctness.description}")
        finally:
            await engine.close()
        return min(faults, 1)

    return asyncio.run(look())


_COMMANDS = {"solve": _solve, "serve": _serve, "worker": _worker, "bench": _bench, "report": _report, "learn": _learn, "doctor": _doctor}

if __name__ == "__main__":
    sys.exit(main())
