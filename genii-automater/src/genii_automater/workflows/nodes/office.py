"""Spreadsheets, reports and PDF pages."""

from __future__ import annotations

import asyncio
import shutil
from typing import Any, Literal

from pydantic import Field

from ...core.errors import ValidationFailed
from ...documents.values import json_value
from ...office import excel, jobs, pdf
from ...office.convert import soffice
from ...office.report import Block, Report
from ...security.isolation import sha256_file
from ...security.permissions import Level, Scope
from .base import Check, Node, NodeResult, Params, StepContext, register
from .documents import render, workbook_checks


class ReadSheetParams(Params):
    file: str
    sheet: str | None = None
    limit: int = Field(2000, ge=1, le=20_000)


@register
class ReadSpreadsheet(Node[ReadSheetParams]):
    type, title, category = "spreadsheet.read", "Read a spreadsheet", "Spreadsheets"
    description = "Reads a table from Excel or CSV and describes the workbook"
    application, scopes = "Excel", (Scope.FILES_READ,)
    params = ReadSheetParams
    outputs = {
        "rows": "Rows as records",
        "columns": "Column names",
        "count": "Rows in the table",
        "sheets": "Sheets and their contents",
    }

    async def run(self, p: ReadSheetParams, ctx: StepContext) -> NodeResult:
        path = ctx.path(p.file)
        frame = await asyncio.to_thread(excel.read_table, path, p.sheet)
        clean, report = excel.clean_table(frame, drop_duplicates=False)
        rows = [{str(k): json_value(v) for k, v in r.items()} for r in clean.head(p.limit).to_dict("records")]
        sheets = (
            [s.model_dump() for s in excel.inspect_workbook(path)] if path.suffix.lower() in (".xlsx", ".xlsm") else []
        )
        return NodeResult({
            "rows": rows, "columns": [str(c) for c in clean.columns], "count": len(clean), "truncated": len(clean) > p.limit, "sheets": sheets,
            "unreadable": report.unreadable,
        })  # fmt: skip


class WriteSheetParams(Params):
    rows: list[dict[str, Any]] = Field(min_length=1)
    columns: list[str] = Field(default_factory=list, description="Order of the columns; all of them when empty")
    totals: list[str] = Field(default_factory=list)
    name: str = "Table"


@register
class WriteSpreadsheet(Node[WriteSheetParams]):
    type, title, category = "spreadsheet.write", "Create a spreadsheet", "Spreadsheets"
    description = "Writes records to a new workbook, with live totals"
    application, level, scopes = "Excel", Level.PREPARE, (Scope.FILES_WRITE,)
    params = WriteSheetParams
    outputs = {"workbook": "Excel file", "count": "Rows written"}

    async def run(self, p: WriteSheetParams, ctx: StepContext) -> NodeResult:
        import pandas as pd

        frame = pd.DataFrame(p.rows, dtype=object)
        if p.columns:
            frame = frame.reindex(columns=p.columns)
        if gaps := [t for t in p.totals if t not in frame.columns]:
            raise ValidationFailed(f"no such column: {', '.join(gaps)}")
        wb, ws = excel.new_workbook(p.name[:31])
        last = excel.write_table(ws, frame, name="Data", totals=p.totals)
        excel.autosize(ws)
        ws.freeze_panes = "A2"
        target = excel.save_new(wb, ctx.new_file(f"{p.name}.xlsx"))
        letters = {c: excel.get_column_letter(i + 1) for i, c in enumerate(frame.columns)}
        expected = {f"{ws.title}!{letters[t]}{last}": round(sum(float(v or 0) for v in frame[t]), 2) for t in p.totals}
        return NodeResult({"workbook": ctx.rel(target), "count": len(frame), "expected": expected})

    async def verify(self, p: WriteSheetParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        written = len(excel.read_table(ctx.path(result.output["workbook"])))
        checks = [Check("every row is in the workbook", written - (1 if p.totals else 0) == len(p.rows), written)]
        return checks + (await workbook_checks(result, ctx) if p.totals else [])


class CellChange(Params):
    sheet: str
    cell: str = Field(pattern=r"^[A-Z]{1,3}[1-9]\d{0,6}$")
    value: Any


class UpdateSheetParams(Params):
    file: str
    changes: list[CellChange] = Field(min_length=1)


@register
class UpdateSpreadsheet(Node[UpdateSheetParams]):
    type, title, category = "spreadsheet.update", "Change an existing spreadsheet", "Spreadsheets"
    description = (
        "Changes cells in a project workbook after approval. The original is kept and the change can be undone"
    )
    application, level, scopes, reversible = "Excel", Level.MODIFY, (Scope.FILES_READ, Scope.FILES_WRITE), True
    params = UpdateSheetParams
    outputs = {"file": "The changed file", "backup": "A copy of the original"}
    idempotent = False

    def _current(self, p: UpdateSheetParams, ctx: StepContext) -> list[dict[str, Any]]:
        from openpyxl import load_workbook

        wb = load_workbook(ctx.path(p.file))
        if gone := {c.sheet for c in p.changes} - set(wb.sheetnames):
            raise ValidationFailed(f"there is no sheet called {', '.join(sorted(gone))}")
        return [
            {"cell": f"{c.sheet}!{c.cell}", "before": json_value(wb[c.sheet][c.cell].value), "after": c.value}
            for c in p.changes
        ]

    async def preview(self, p: UpdateSheetParams, ctx: StepContext) -> dict[str, Any]:
        return {"file": p.file, "changes": self._current(p, ctx)}

    def files(self, p: UpdateSheetParams, ctx: StepContext) -> list[Any]:
        return [ctx.path(p.file)]

    async def run(self, p: UpdateSheetParams, ctx: StepContext) -> NodeResult:
        from openpyxl import load_workbook

        path = ctx.path(p.file)
        backup = ctx.new_file(path.name, "originals")
        shutil.copy2(path, backup)
        wb = load_workbook(path, keep_vba=path.suffix.lower() == ".xlsm")
        for c in p.changes:
            excel.set_cell(wb[c.sheet][c.cell], c.value)
        staged = path.with_name(f".{path.name}.genii")
        wb.save(staged)
        staged.replace(path)  # the file is either the old one or the new one, never half written
        undo = {"file": ctx.rel(path), "backup": ctx.rel(backup), "after": sha256_file(path)}
        return NodeResult({"file": ctx.rel(path), "backup": ctx.rel(backup)}, undo=undo)

    async def verify(self, p: UpdateSheetParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        now = self._current(p, ctx)
        wrong = [c for c in now if str(c["before"]) != str(json_value(excel.spreadsheet_safe(c["after"])))]
        return [Check("every changed cell holds its new value", not wrong, wrong or None)]

    async def undo(self, undo: dict[str, Any], ctx: StepContext) -> str:
        path = ctx.path(undo["file"])
        if sha256_file(path) != undo["after"]:
            raise ValidationFailed(
                "the file has been changed since, so it was not replaced; the original is kept with this run"
            )
        shutil.copy2(ctx.path(undo["backup"]), path)
        return f"{path.name} restored"


class PerformanceParams(Params):
    files: list[str] = Field(min_length=1)
    title: str = "Performance report"
    actual: str | None = Field(None, description="Column with the results; found automatically when empty")
    target: str | None = None
    currency: str = "GBP"
    formats: list[Literal["docx", "pdf", "pptx"]] = Field(default_factory=lambda: ["docx", "pdf"])


@register
class PerformanceReport(Node[PerformanceParams]):
    type, title, category = "report.performance", "Performance report", "Office"
    description = (
        "Consolidates workbooks with different headings, calculates performance, draws charts and writes the report"
    )
    application, level, scopes = "Excel", Level.PREPARE, (Scope.FILES_READ, Scope.FILES_WRITE)
    params = PerformanceParams
    outputs = {
        "workbook": "Consolidated workbook",
        "reports": "Report files",
        "totals": "Headline totals",
        "rows": "Rows consolidated",
        "common_fields": "Fields the workbooks share",
        "renamed": "Headings that were matched",
    }
    typical_seconds = 15

    async def run(self, p: PerformanceParams, ctx: StepContext) -> NodeResult:
        files = ctx.paths(p.files)
        c = await asyncio.to_thread(excel.consolidate, files)
        found = jobs.analyse(c.frame, actual=p.actual, target=p.target, currency=p.currency)
        target = ctx.new_file(f"{p.title} - data.xlsx")
        expected = await asyncio.to_thread(jobs.performance_workbook, found, target)
        report = await asyncio.to_thread(
            jobs.performance_report, found, ctx.outdir / "charts", title=p.title, sources=[f.name for f in files]
        )
        reports = [ctx.rel(await asyncio.to_thread(render, report, ctx.new_file(f"{p.title}.{f}"))) for f in p.formats]
        control = {m: round(sum(t.get(m, 0.0) for t in c.control_totals.values()), 2) for m in found.totals}
        return NodeResult({
            "workbook": ctx.rel(target), "reports": reports, "totals": found.totals, "control_totals": control, "rows": len(c.frame),
            "common_fields": c.common_fields, "renamed": c.renamed, "expected": expected, "totals_verified": soffice() is not None,
        })  # fmt: skip

    async def verify(self, p: PerformanceParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        o = result.output
        same = all(abs(v - o["control_totals"][k]) <= 0.01 for k, v in o["totals"].items())
        return [
            Check("the consolidated totals equal the totals of the source files", same),
            *await workbook_checks(result, ctx),
        ]


class ReportParams(Params):
    title: str
    subtitle: str = ""
    blocks: list[Block] = Field(min_length=1)
    formats: list[Literal["docx", "pdf", "pptx"]] = Field(default_factory=lambda: ["docx"])


@register
class GenerateReport(Node[ReportParams]):
    type, title, category = "report.generate", "Write a report", "Office"
    description = "Writes headings, text, tables and figures to Word, PDF or PowerPoint"
    application, level, scopes = "Word", Level.PREPARE, (Scope.FILES_WRITE,)
    params = ReportParams
    outputs = {"files": "Report files"}
    typical_seconds = 4

    async def run(self, p: ReportParams, ctx: StepContext) -> NodeResult:
        blocks = [b.model_copy(update={"path": str(ctx.path(b.path))}) if b.path else b for b in p.blocks]
        report = Report(title=p.title, subtitle=p.subtitle, blocks=blocks)
        files = [ctx.rel(await asyncio.to_thread(render, report, ctx.new_file(f"{p.title}.{f}"))) for f in p.formats]
        return NodeResult({"files": files})


class PdfParams(Params):
    files: list[str] = Field(min_length=1)
    action: Literal["merge", "split"] = "merge"
    name: str = "Combined"


@register
class PdfPages(Node[PdfParams]):
    type, title, category = "pdf.pages", "Merge or split PDF", "Office"
    description = "Joins PDF files, or splits one into single pages. The originals are not changed"
    application, level, scopes = "PDF", Level.PREPARE, (Scope.FILES_READ, Scope.FILES_WRITE)
    params = PdfParams
    outputs = {"files": "New files"}

    async def run(self, p: PdfParams, ctx: StepContext) -> NodeResult:
        paths = ctx.paths(p.files)
        if p.action == "merge":
            return NodeResult({"files": [ctx.rel(pdf.merge(paths, ctx.new_file(f"{p.name}.pdf")))]})
        return NodeResult({"files": [ctx.rel(f) for x in paths for f in pdf.split(x, ctx.outdir)]})


class AuditReportParams(Params):
    title: str = "Audit report"
    formats: list[Literal["docx", "pdf"]] = Field(default_factory=lambda: ["pdf"])


@register
class AuditReport(Node[AuditReportParams]):
    type, title, category = "report.audit", "Audit report", "Office"
    description = "Writes down what this run did so far: every step, who approved what, and a fingerprint of every file"
    application, level, scopes = "Audit trail", Level.PREPARE, (Scope.FILES_WRITE,)
    params = AuditReportParams
    outputs = {
        "files": "Report files",
        "events": "Audit events covered",
        "intact": "Whether the audit trail is unbroken",
    }

    async def run(self, p: AuditReportParams, ctx: StepContext) -> NodeResult:
        chain = ctx.runtime.audit.verify(ctx.org_id)
        if not chain["intact"]:
            raise ValidationFailed("the audit trail has been altered", **chain)
        report, events = await asyncio.to_thread(audit_report, ctx, p.title, chain)
        files = [ctx.rel(await asyncio.to_thread(render, report, ctx.new_file(f"{p.title}.{f}"))) for f in p.formats]
        return NodeResult({"files": files, "events": events, "intact": True, "chain_head": chain["head"]})


def audit_report(ctx: StepContext, title: str, chain: dict[str, Any]) -> tuple[Report, int]:
    from sqlalchemy import select

    from ...storage.models import Approval, Execution, StepRecord, User

    with ctx.runtime.db.session() as s:
        ex = s.get_one(Execution, ctx.execution_id)
        steps = s.scalars(select(StepRecord).where(StepRecord.execution_id == ex.id, StepRecord.step_key != ctx.step_key).order_by(StepRecord.id)).all()  # fmt: skip
        approvals = s.scalars(
            select(Approval).where(Approval.execution_id == ex.id).order_by(Approval.created_at)
        ).all()
        people = dict(s.execute(select(User.id, User.name).where(User.org_id == ctx.org_id)).all())  # type: ignore[arg-type]
    events = ctx.runtime.audit.events(ctx.org_id, execution_id=ctx.execution_id, limit=10_000)
    outcome = {"completed": "Completed", "skipped": "Not needed", "failed": "Failed", "rejected": "Rejected"}
    rows = [
        [r.name, r.application, f"{r.level} {Level(r.level).label}", outcome.get(r.state, r.state), f"{r.finished_at:%d %b %H:%M:%S}" if r.finished_at else "",
         f"{len(r.verification['checks'])} passed" if r.verification and r.verification["checks"] else ""]
        for r in steps if "[" not in r.step_key
    ]  # fmt: skip
    decisions = [
        [a.title, "Approval" if a.kind == "approval" else "Question", a.state.capitalize(), people.get(a.decided_by or "", a.decided_by or ""),
         f"{a.decided_at:%d %b %Y %H:%M} UTC" if a.decided_at else "", a.reason or ""]
        for a in approvals
    ]  # fmt: skip
    files = [
        [ctx.rel(f), f"{f.stat().st_size:,}", sha256_file(f)[:32]]
        for f in sorted(ctx.outdir.rglob("*"))
        if f.is_file() and f.suffix != ".png"
    ]
    report = Report(title=title, subtitle=f"Run {ex.id}")
    report.paragraph(
        f"Started {ex.started_at:%d %B %Y at %H:%M} UTC by {ctx.identity.name}. This report covers {len(events)} audit events."
    )
    report.heading("What was done").table([["Step", "Application", "Level", "Outcome", "Finished", "Checks"], *rows])
    if decisions:
        report.heading("Who decided").table([["Request", "Type", "Decision", "By", "When", "Reason"], *decisions])
    if files:
        report.heading("Files produced").table([["File", "Bytes", "SHA-256, first 32 digits"], *files])
    report.heading("Integrity").paragraph(
        f"Each audit event is chained to the one before it. The chain of {chain['events']} events for this organisation was checked and is "
        f"unbroken. Its last link is {chain['head'][:32]}."
    )
    return report, len(events)
