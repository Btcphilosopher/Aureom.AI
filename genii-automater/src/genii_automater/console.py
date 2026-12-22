"""Using GENII from a terminal: showing plans, runs and requests, and asking the person at the keyboard."""

from __future__ import annotations

import asyncio
import json
import re
import sys
from datetime import datetime
from pathlib import Path
from typing import Any

import click
from rich import box
from rich.console import Console
from rich.markup import escape
from rich.panel import Panel
from rich.table import Table

from .approvals.decisions import check_answers
from .config import Settings
from .core.dispatch import CeleryDispatcher, LocalDispatcher
from .core.errors import ValidationFailed
from .core.orchestrator import Orchestrator
from .core.planner import Plan, Planner
from .core.runtime import Runtime
from .core.state import ExecutionState
from .security.permissions import Identity, Level
from .storage.repositories import Accounts
from .workflows.definition import WorkflowDefinition
from .workflows.engine import Engine

out = Console(highlight=False)
LEVEL_STYLE = {1: "green", 2: "cyan", 3: "yellow", 4: "red"}
STATE_STYLE = {
    "completed": "green",
    "failed": "red",
    "rejected": "yellow",
    "cancelled": "yellow",
    "waiting_approval": "magenta",
    "waiting_input": "magenta",
    "running": "cyan",
}
#: A folder handed over by "this folder" must stay a reasonable size.
MAX_FILES, MAX_BYTES = 500, 500 * 2**20


class Desk:
    """One person working with a local installation."""

    def __init__(
        self, settings: Settings | None = None, *, runtime: Runtime | None = None, identity: Identity | None = None
    ) -> None:
        self.rt = runtime or Runtime(settings)
        if runtime is None:
            self.rt.db.migrate(automatic=self.rt.settings.env == "local")
        self.who = identity or Accounts(self.rt.db).local_operator()
        self.engine = Engine(self.rt)
        self.dispatcher = (
            LocalDispatcher(self.engine) if self.rt.settings.queue_backend == "local" else CeleryDispatcher(self.rt)
        )
        self.orc = Orchestrator(self.rt, self.dispatcher)
        self.planner = Planner(self.rt)

    async def __aenter__(self) -> Desk:
        return self

    async def __aexit__(self, *_: Any) -> None:
        if isinstance(self.dispatcher, LocalDispatcher):
            await self.dispatcher.stop()
        await self.rt.close()

    # --- files ---

    def bring_in(self, paths: list[Path], project_id: str = "default") -> list[str]:
        """Copy files and folders into the workspace. The originals are never opened for writing."""
        w = self.rt.workspace(self.who.org_id, project_id)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
        given = []
        for p in paths:
            if p.is_dir():
                folder = f"{p.resolve().name}-{stamp}"
                for f in documents_in(p):
                    w.import_file(f, folder)
                (w.files / folder).mkdir(exist_ok=True)
                given.append(f"files/{folder}")
            else:
                given.append(w.relative(w.import_file(p, stamp)))
        return given

    def path(self, value: str, project_id: str = "default") -> Path:
        return self.rt.workspace(self.who.org_id, project_id).resolve(value)

    # --- runs ---

    async def settle(self, execution_id: str) -> dict[str, Any]:
        """Wait until the run ends or needs a person, showing each step as it finishes."""
        shown: dict[str, str] = {}
        while True:
            ex = self.orc.execution(self.who, execution_id)
            for s in ex["steps"]:
                if s["state"] in ("completed", "failed", "skipped") and shown.get(s["key"]) != s["state"]:
                    shown[s["key"]] = s["state"]
                    if "[" not in s["key"] or s["state"] == "failed":
                        show_step(s)
            if ex["state"] not in (ExecutionState.PENDING, ExecutionState.RUNNING):
                return ex
            await asyncio.sleep(0.15)

    async def see_through(self, execution_id: str, *, ask: bool = True, decide: Any = None) -> dict[str, Any]:
        """Follow a run to its end, putting each request to the person at the keyboard."""
        ex = await self.settle(execution_id)
        while ex["state"] in (ExecutionState.WAITING_APPROVAL, ExecutionState.WAITING_INPUT):
            pending = [a for a in ex["approvals"] if a["state"] == "pending"]
            for a in pending:
                show_request(a)
                if decide is not None:
                    approve, reason, response = decide(a)
                elif ask and sys.stdin.isatty():
                    approve, reason, response = ask_person(a)
                else:
                    out.print(
                        f"\nThis run is waiting for a person. Continue with:\n  genii-automater approvals answer {a['id']}",
                        soft_wrap=True,
                    )
                    return ex
                self.orc.decide(self.who, a["id"], approve=approve, reason=reason, response=response)
            ex = await self.settle(execution_id)
        show_result(ex, self)
        return ex


def documents_in(folder: Path) -> list[Path]:
    files = [f for f in sorted(folder.iterdir()) if f.is_file() and not f.name.startswith((".", "~$"))]
    if len(files) > MAX_FILES or sum(f.stat().st_size for f in files) > MAX_BYTES:
        raise click.ClickException(
            f"{folder} holds more than {MAX_FILES} files or {MAX_BYTES // 2**20} MB; choose a smaller folder"
        )
    return files


def wants_current_folder(instruction: str) -> bool:
    return bool(
        re.search(
            r"\b(this|the current) (folder|directory)\b|\bthese (\w+ ){0,3}(files|forms|workbooks|documents|invoices|pdfs|spreadsheets|contracts)\b",
            instruction.lower(),
        )
    )


# --- showing ---


def level_mark(level: int, label: str) -> str:
    return f"[{LEVEL_STYLE[level]}]{level} {label}[/]"


def duration(seconds: float) -> str:
    return (
        f"{seconds:.0f} seconds"
        if seconds < 90
        else f"{seconds / 60:.0f} minutes"
        if seconds < 5400
        else f"{seconds / 3600:.1f} hours"
    )


def show_plan(plan: Plan) -> None:
    out.print()
    out.print(Panel(escape(plan.interpretation), title="What I understood", title_align="left", box=box.ROUNDED))
    t = Table(box=box.SIMPLE_HEAD, title="What will happen", title_justify="left", title_style="bold")
    for c in ("", "Step", "Application", "Level", ""):
        t.add_column(c)
    for i, a in enumerate(plan.actions, 1):
        t.add_row(
            str(i),
            ("  for each: " if a.repeated else "") + escape(a.title),
            a.application,
            level_mark(a.level, a.level_label),
            "asks you first" if a.approval else "",
        )
    out.print(t)
    facts = Table(box=None, show_header=False, padding=(0, 2, 0, 0))
    facts.add_column(style="dim")
    facts.add_column()
    facts.add_row("Applications", ", ".join(plan.applications) or "none")
    for s in plan.sources:
        value = (
            ", ".join(map(str, s.value[:6])) + (f" and {len(s.value) - 6} more" if len(s.value) > 6 else "")
            if isinstance(s.value, list)
            else str(s.value or "")
        )
        facts.add_row(
            escape(s.label),
            escape(value) if s.ready and value else "optional" if s.ready else "[yellow]still needed[/]",
        )
    facts.add_row("You will get", ", ".join(plan.outputs) or "nothing besides the record of the run")
    facts.add_row("Done when", escape("; ".join(plan.completion)))
    facts.add_row("Highest level", level_mark(plan.permission_level, plan.permission_label))
    facts.add_row("Estimated time", duration(plan.estimated_seconds) + ", without waiting for people")
    if plan.schedule:
        facts.add_row("Runs", plan.schedule)
    if plan.similar:
        facts.add_row("Similar to", escape(", ".join(plan.similar)))
    facts.add_row("Planned by", plan.planned_by)
    out.print(facts)
    for n in plan.notes:
        out.print(f"  [yellow]Note[/] {escape(n)}")


def show_step(s: dict[str, Any]) -> None:
    if (s.get("output") or {}).get("simulated"):
        s = {**s, "state": "simulated"}
    mark = {
        "completed": "[green]done[/]   ",
        "failed": "[red]failed[/] ",
        "skipped": "[dim]skipped[/]",
        "simulated": "[cyan]tested[/] ",
    }[s["state"]]
    took = f" [dim]{s['duration']:.1f} s[/]" if s.get("duration") else ""
    note = f" [red]{escape(s['error']['message'])}[/]" if s.get("error") else ""
    out.print(f"  {mark} {escape(s['name'])}{took}{note}")


def _cell(value: Any) -> str:
    if value is True or value is False:
        return "yes" if value else "no"
    if isinstance(value, float):
        return f"{value:g}"
    if isinstance(value, dict | list):
        return json.dumps(value, ensure_ascii=False, default=str)
    return "" if value is None else str(value)


def _has_parts(value: Any) -> bool:
    return isinstance(value, dict) or (isinstance(value, list) and any(isinstance(v, dict) for v in value))


def show_value(name: str, value: Any, indent: str = "  ") -> None:
    """A readable form of any part of a preview. Nothing is left out without saying so."""
    label = name if "/" in name else name.replace("_", " ").capitalize()
    if value in (None, "", [], {}):
        return
    if isinstance(value, list) and all(isinstance(v, dict) for v in value):
        if any(isinstance(v.get("review"), list) for v in value):
            for v in value:
                show_value(str(v.get("file") or v.get("subject") or label), v["review"], indent)
            return
        columns = [
            k
            for k in dict.fromkeys(k for v in value for k in v)
            if any(v.get(k) not in (None, "", [], {}) for v in value)
        ]
        if {"label", "value", "source"} <= set(columns):
            columns = [
                c for c in ("record", "label", "value", "source", "confidence", "status", "reason") if c in columns
            ]
        nested = any(_has_parts(v.get(c)) or "\n" in _cell(v.get(c)) for v in value for c in columns)
        if nested or len(columns) > max(7, out.width // 13):  # too much for a table: one block per row
            for v in value:
                title = v.get("title") or v.get("name") or v.get("file") or label
                out.print(f"{indent}[bold]{escape(str(title))}[/]")
                for k in columns:
                    repeated = k == "connector" and v.get(k) == v.get("application")
                    if k not in ("title", "step") and not repeated:
                        show_value(k, v.get(k), indent + "  ")
            return
        t = Table(box=box.SIMPLE_HEAD, title=escape(label), title_justify="left", title_style="bold")
        for c in columns:
            t.add_column(c.replace("_", " ").capitalize(), overflow="fold")
        for v in value[:60]:
            t.add_row(*(escape(_cell(v.get(c))) for c in columns))
        out.print(t)
        if len(value) > 60:
            out.print(f"{indent}... and {len(value) - 60} more rows")
    elif isinstance(value, list):
        out.print(f"{indent}[dim]{escape(label)}[/] {escape(', '.join(_cell(v) for v in value))}")
    elif isinstance(value, dict):
        out.print(f"{indent}[dim]{escape(label)}[/]")
        for k, v in value.items():
            show_value(k, v, indent + "  ")
    elif "\n" in _cell(value):
        out.print(f"{indent}[dim]{escape(label)}[/]")
        for line in _cell(value).splitlines():
            out.print(f"{indent}  {escape(line)}")
    else:
        out.print(f"{indent}[dim]{escape(label)}[/] {escape(_cell(value))}")


def show_request(a: dict[str, Any]) -> None:
    what = "Approval needed" if a["kind"] == "approval" else "Information needed"
    out.print()
    out.rule(f"[bold magenta]{what}[/]", align="left")
    out.print(
        f"[bold]{escape(a['title'])}[/]"
        + (f"  {level_mark(a['level'], Level(a['level']).label)}" if a["kind"] == "approval" else "")
    )
    if a["kind"] == "input":
        for q in a["preview"].get("fields") or []:
            out.print(f"  {escape(q['label'])}")
        return
    for k, v in a["preview"].items():
        show_value(k, v)


def show_result(ex: dict[str, Any], desk: Desk) -> None:
    out.print()
    style = STATE_STYLE.get(ex["state"], "white")
    out.print(
        f"[{style} bold]{ex['state'].replace('_', ' ').capitalize()}[/]  {escape(ex['automation'])}  [dim]{ex['id']}, {duration(ex['active_seconds'])} of work[/]"
    )
    if ex["error"]:
        out.print(f"  [red]{escape(ex['error']['message'])}[/]")
    for c in (ex["completion"] or {}).get("checks", []):
        out.print(f"  {'[green]yes[/]' if c['ok'] else '[red]no[/] '} {escape(c['description'])}")
    for k, v in (ex["outputs"] or {}).items():
        files = [
            f for f in (v if isinstance(v, list) else [v]) if isinstance(f, str) and f.startswith(("files/", "runs/"))
        ]
        if files:
            for f in files:
                out.print(
                    f"  [dim]{escape(k.replace('_', ' '))}[/] {escape(str(desk.path(f, ex['project_id'])))}",
                    soft_wrap=True,
                )
        elif isinstance(v, list) and v and all(isinstance(x, dict) for x in v):
            show_value(k, v)
        elif v not in (None, "", [], {}):
            text = _cell(v)
            out.print(
                f"  [dim]{escape(k.replace('_', ' '))}[/] {escape(text if len(text) < 400 else text[:400] + ' ...')}"
            )


# --- asking ---


def ask_person(a: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    if a["kind"] == "input":
        return ask_questions(a["preview"])
    if not click.confirm("Approve exactly this?", default=False):
        return False, click.prompt("Reason"), {}
    given: dict[str, bool | str] = {}
    for d in a["preview"].get("attestations") or []:
        if d["type"] == "checkbox":
            given[d["field"]] = click.confirm(f"Declaration: {d['wording']}\nDo you declare this?", default=False)
        elif (text := click.prompt(d["wording"], default="", show_default=False)) != "":
            given[d["field"]] = text
    return True, "", {"attestations": given} if given else {}


def ask_questions(preview: dict[str, Any]) -> tuple[bool, str, dict[str, Any]]:
    answers: dict[str, Any] = {}
    for q in preview.get("fields") or []:
        out.print(f"\n[bold]{escape(q['label'])}[/]{'' if q.get('required') else ' [dim](optional)[/]'}")
        if q.get("reason"):
            out.print(f"  {escape(q['reason'])}")
        for x in q.get("alternatives") or []:
            out.print(
                f"  [dim]found[/] {escape(_cell(x.get('value')))} [dim]in {escape(str(x.get('source') or ''))}[/]"
            )
        options = q.get("options") or []
        for n, o in enumerate(options, 1):
            out.print(f"  {n}. {escape(o['label'])}")
        default = _cell(q.get("found")) if q.get("found") not in (None, "") else ""
        while True:
            text = click.prompt("  Answer", default=default, show_default=bool(default)).strip()
            if options and text.isdigit() and 1 <= int(text) <= len(options):
                text = options[int(text) - 1]["value"]
            if text:
                try:
                    check_answers([q], {q["name"]: text})
                    break
                except ValidationFailed as exc:
                    out.print(f"  [red]{escape(exc.detail['fields'][q['name']])}[/]")
                    continue
            if not q.get("required"):
                break
            if click.confirm("This is needed. Stop the run instead?", default=False):
                return False, "the information is not available", {}
        if text:
            answers[q["name"]] = text
    return True, "", answers


async def decide_plan(desk: Desk, plan: Plan, project_id: str) -> Plan | None:
    """Approve, edit or reject. Editing opens the workflow and checks it again."""
    while True:
        choice = click.prompt("\nApprove, edit or reject", type=click.Choice(["a", "e", "r"]), default="a")
        if choice == "a":
            return plan
        if choice == "r":
            return None
        text = click.edit(
            json.dumps({"definition": plan.definition, "inputs": plan.default_inputs}, indent=2, ensure_ascii=False),
            extension=".json",
        )
        if text is None:
            continue
        try:
            changed = json.loads(text)
            plan = await desk.planner.describe(
                desk.who, WorkflowDefinition.model_validate(changed["definition"]), instruction=plan.instruction, interpretation=plan.interpretation,
                defaults=changed.get("inputs") or {}, by="a person", project_id=project_id, manual_minutes=plan.manual_minutes,
            )  # fmt: skip
        except Exception as exc:
            out.print(f"[red]{escape(getattr(exc, 'message', str(exc)))}[/]")
            continue
        show_plan(plan)


def missing_inputs(desk: Desk, plan: Plan, project_id: str) -> None:
    for s in plan.sources:
        if s.ready:
            continue
        kind = next(i["type"] for i in plan.definition["inputs"] if i["name"] == s.name)
        if kind not in ("file", "files", "folder"):
            plan.default_inputs[s.name] = click.prompt(s.label)
            continue
        given = click.prompt(f"{s.label} (path{'s, separated by commas' if kind == 'files' else ''})")
        paths = [Path(p.strip()).expanduser() for p in given.split(",") if p.strip()]
        for p in paths:
            if not p.exists():
                raise click.ClickException(f"{p} does not exist")
        found = desk.bring_in(paths, project_id)
        plan.default_inputs[s.name] = found if kind == "files" else found[0]
