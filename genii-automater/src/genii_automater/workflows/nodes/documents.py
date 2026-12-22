"""Reading, understanding and generating documents."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Literal

from pydantic import Field

from ...core.errors import GeniiError, ValidationFailed
from ...documents.classification import classify
from ...documents.extraction import (
    ExtractionField,
    ExtractionSchema,
    Invoice,
    InvoiceIssue,
    compare_documents,
    extract_fields,
    extract_invoice,
    flag_duplicates,
    load_document,
    summarise_text,
    validate_invoice,
)
from ...office import excel, jobs, pdf, word
from ...office.convert import convert, soffice
from ...office.report import Report
from ...security.isolation import find_embedded_instructions, sha256_file
from ...security.permissions import Level, Scope
from .base import Check, Node, NodeResult, Params, StepContext, register

READABLE = {
    ".pdf",
    ".docx",
    ".xlsx",
    ".xlsm",
    ".pptx",
    ".csv",
    ".tsv",
    ".txt",
    ".html",
    ".htm",
    ".json",
    ".png",
    ".jpg",
    ".jpeg",
    ".tif",
    ".tiff",
    ".md",
}


class ListParams(Params):
    folder: str = "."
    pattern: str = Field("*", description="Such as *.pdf")
    readable_only: bool = True


@register
class ListFiles(Node[ListParams]):
    type, title, category = "files.list", "List files", "Files"
    description = "Lists the files in a project folder"
    application, scopes = "Files", (Scope.FILES_READ,)
    params = ListParams
    outputs = {"files": "Paths", "count": "How many"}
    typical_seconds = 0.2

    async def run(self, p: ListParams, ctx: StepContext) -> NodeResult:
        folder = ctx.path(p.folder)
        if not folder.is_dir():
            raise ValidationFailed(f"'{p.folder}' is not a folder")
        if ".." in p.pattern or p.pattern.startswith("/"):
            raise ValidationFailed("the pattern must stay inside the folder")
        found = [f for f in sorted(folder.glob(p.pattern)) if f.is_file() and not f.name.startswith((".", "~$"))]
        if p.readable_only:
            found = [f for f in found if f.suffix.lower() in READABLE]
        return NodeResult({"files": [ctx.rel(f) for f in found], "count": len(found)})


class FileParams(Params):
    file: str


@register
class ReadDocument(Node[FileParams]):
    type, title, category = "document.read", "Read a document", "Documents"
    description = "Extracts text and tables from PDF, Word, Excel, PowerPoint, CSV, text, HTML, JSON or an image"
    application, scopes = "Documents", (Scope.FILES_READ, Scope.DOCUMENTS)
    params = FileParams
    outputs = {
        "text": "Text",
        "tables": "Tables",
        "pages": "Pages",
        "type": "Kind of document",
        "summary": "Main points",
        "warnings": "Things to know",
    }

    async def run(self, p: FileParams, ctx: StepContext) -> NodeResult:
        path = ctx.path(p.file)
        doc = await asyncio.to_thread(load_document, path)
        kind = classify(doc)
        warnings = doc.warnings + [
            f'text addressed to an automated reader, which has no effect: "{t}"'
            for t in find_embedded_instructions(doc.text)
        ]
        ctx.runtime.record_document(
            ctx, path, doc.sha256, kind.type, kind.confidence, {"pages": doc.pages, "warnings": warnings}
        )
        return NodeResult({
            "text": doc.text[:200_000], "tables": [{"sheet": t.sheet, "page": t.page, "rows": t.rows[:500]} for t in doc.tables], "pages": doc.pages,
            "type": kind.type, "type_confidence": kind.confidence, "method": doc.method, "summary": summarise_text(doc.text), "warnings": warnings,
        })  # fmt: skip


class ExtractParams(FileParams):
    fields: list[ExtractionField] = Field(min_length=1)


@register
class ExtractDocument(Node[ExtractParams]):
    type, title, category = "document.extract", "Extract fields", "Documents"
    description = "Finds named fields in a document, each with its place in the document and a confidence"
    application, scopes = "Documents", (Scope.FILES_READ, Scope.DOCUMENTS)
    params = ExtractParams
    outputs = {
        "values": "Values by name",
        "evidence": "Where each value came from",
        "missing": "Required fields that were not found",
    }

    async def run(self, p: ExtractParams, ctx: StepContext) -> NodeResult:
        path = ctx.path(p.file)
        doc = await asyncio.to_thread(load_document, path)
        schema = ExtractionSchema(name="fields", fields=p.fields)
        found = extract_fields(doc, schema)
        gaps = [f for f in p.fields if found[f.name].value is None]
        if gaps:
            found |= await ctx.runtime.reasoning.extract_missing(doc, ExtractionSchema(name="gaps", fields=gaps))
        missing = [f.name for f in p.fields if f.required and found[f.name].value is None]
        confidence = sum(e.confidence for e in found.values()) / len(found)
        ctx.runtime.record_document(
            ctx, path, doc.sha256, "extracted", round(confidence, 3), {k: v.value for k, v in found.items()}, "review" if missing else "processed"
        )  # fmt: skip
        return NodeResult({
            "values": {k: v.value for k, v in found.items()}, "evidence": {k: v.model_dump(mode="json") for k, v in found.items()}, "missing": missing,
        })  # fmt: skip


class CompareParams(Params):
    first: str
    second: str


@register
class CompareDocuments(Node[CompareParams]):
    type, title, category = "document.compare", "Compare documents", "Documents"
    description = "Lists the differences between two documents or workbooks"
    application, scopes = "Documents", (Scope.FILES_READ, Scope.DOCUMENTS)
    params = CompareParams
    outputs = {"identical": "True or false", "differences": "What changed"}

    async def run(self, p: CompareParams, ctx: StepContext) -> NodeResult:
        a, b = ctx.path(p.first), ctx.path(p.second)

        def work() -> dict[str, Any]:
            if a.suffix == b.suffix == ".xlsx":
                out = excel.compare_workbooks(a, b)
                return {"identical": out["identical"], "differences": out["changes"][:500]}
            if a.suffix == b.suffix == ".docx":
                changes = word.compare_docx(a, b)
                return {"identical": not changes, "differences": changes}
            result = compare_documents(load_document(a), load_document(b))
            return {"identical": result.get("identical", not any(result.values())), "differences": result}

        return NodeResult(await asyncio.to_thread(work))


class InvoiceParams(Params):
    files: list[str] = Field(min_length=1)
    known_suppliers: list[str] = Field(
        default_factory=list, description="Approved suppliers; others are marked for review"
    )


@register
class ExtractInvoices(Node[InvoiceParams]):
    type, title, category = "invoice.extract", "Extract invoices", "Documents"
    description = "Reads invoices, checks their arithmetic and dates, and finds duplicates and unknown suppliers"
    application, scopes = "Documents", (Scope.FILES_READ, Scope.DOCUMENTS)
    params = InvoiceParams
    outputs = {
        "invoices": "Records",
        "passed": "Records that passed every check",
        "count": "How many",
        "checked": "Passed",
        "review": "Need a look",
        "exceptions": "Failed a check",
        "anomalies": "What was found",
    }
    typical_seconds = 12

    async def run(self, p: InvoiceParams, ctx: StepContext) -> NodeResult:
        files = ctx.paths(p.files)
        out: list[Invoice] = []
        for i, f in enumerate(files, start=1):
            await ctx.progress(f"reading {f.name} ({i} of {len(files)})")
            try:
                doc = await asyncio.to_thread(load_document, f)
                inv = extract_invoice(doc, known_suppliers=p.known_suppliers or None)
                inv.issues = validate_invoice(inv)
                for text in find_embedded_instructions(doc.text):
                    inv.issues.append(InvoiceIssue(code="embedded_instruction", severity="warning", message=f'contains text addressed to an automated reader, which was ignored: "{text}"'))  # fmt: skip
            except GeniiError as exc:  # one unreadable file must not hide the rest
                inv = Invoice(source_document=f.name, sha256=sha256_file(f), issues=[InvoiceIssue(code="unreadable", severity="error", message=exc.message)])  # fmt: skip
            out.append(inv)
        flag_duplicates(out)
        for inv, f in zip(out, files, strict=True):
            data = inv.model_dump(mode="json", exclude={"fields"})
            ctx.runtime.record_document(
                ctx, f, inv.sha256 or sha256_file(f), "invoice", inv.confidence, data, inv.status
            )
        counts = {s: sum(i.status == s for i in out) for s in ("ok", "review", "exception")}
        return NodeResult({
            "invoices": [i.model_dump(mode="json") | {"status": i.status} for i in out], "count": len(out), "checked": counts["ok"],
            "passed": [i.model_dump(mode="json", exclude={"fields", "issues"}) for i in out if i.status == "ok"], "review": counts["review"], "exceptions": counts["exception"],
            "anomalies": [{"file": i.source_document, "supplier": i.supplier, "invoice": i.invoice_number, "severity": x.severity, "message": x.message} for i in out for x in i.issues],
        })  # fmt: skip

    async def verify(self, p: InvoiceParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        return [Check("every file has a record", result.output["count"] == len(p.files))]


class RegisterParams(Params):
    invoices: list[dict[str, Any]] = Field(min_length=1)
    name: str = "Invoice register"
    formats: list[Literal["docx", "pdf"]] = ["docx", "pdf"]


@register
class InvoiceRegister(Node[RegisterParams]):
    type, title, category = "invoice.register", "Invoice workbook and report", "Office"
    description = "Writes a consolidated workbook with live totals, and a report of what needs attention"
    application, level, scopes = "Excel", Level.PREPARE, (Scope.FILES_WRITE,)
    params = RegisterParams
    outputs = {
        "workbook": "Excel file",
        "reports": "Report files",
        "totals_verified": "Whether the totals were recalculated independently",
    }
    typical_seconds = 10

    async def run(self, p: RegisterParams, ctx: StepContext) -> NodeResult:
        items = [Invoice.model_validate({k: v for k, v in i.items() if k != "status"}) for i in p.invoices]
        target = ctx.new_file(f"{p.name}.xlsx")
        expected = await asyncio.to_thread(jobs.invoice_register, items, target)
        report = await asyncio.to_thread(jobs.invoice_report, items, ctx.outdir / "charts")
        reports = [
            ctx.rel(await asyncio.to_thread(render, report, ctx.new_file(f"{p.name} - report.{f}"))) for f in p.formats
        ]
        return NodeResult(
            {
                "workbook": ctx.rel(target),
                "reports": reports,
                "expected": expected,
                "totals_verified": soffice() is not None,
            }
        )

    async def verify(self, p: RegisterParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        return await workbook_checks(result, ctx)


async def workbook_checks(result: NodeResult, ctx: StepContext) -> list[Check]:
    """Recalculate the workbook with LibreOffice and compare every total with an independent sum."""
    path = ctx.path(result.output["workbook"])
    checks = [Check("the workbook opens", bool(excel.inspect_workbook(path)))]
    if soffice():
        import tempfile

        with tempfile.TemporaryDirectory(prefix="genii-calc-") as tmp:
            v = await asyncio.to_thread(excel.verify_totals, path, result.output["expected"], Path(tmp))
        wrong = [c for c in v["checks"] if not c["ok"]] + v["formula_errors"]
        checks.append(
            Check(f"{len(v['checks'])} formula totals agree with an independent calculation", v["ok"], wrong or None)
        )
    return checks


def render(report: Report, path: Path) -> Path:
    from ...office import powerpoint

    return {".docx": word.render_docx, ".pdf": pdf.render_pdf, ".pptx": powerpoint.render_pptx}[path.suffix](
        report, path
    )


class GenerateParams(Params):
    template: str = Field(description="A Word template with {{ placeholders }}")
    values: dict[str, Any]
    name: str = ""
    also_pdf: bool = False


@register
class GenerateDocument(Node[GenerateParams]):
    type, title, category = "document.generate", "Generate from a template", "Office"
    description = "Completes an approved Word template. A missing value stops the step; nothing is made up"
    application, level, scopes = "Word", Level.PREPARE, (Scope.FILES_READ, Scope.FILES_WRITE)
    params = GenerateParams
    deferred = ()
    outputs = {"file": "Word file", "files": "All files", "filled": "Placeholders completed"}
    typical_seconds = 6

    async def run(self, p: GenerateParams, ctx: StepContext) -> NodeResult:
        template = ctx.path(p.template)
        values = {"today": f"{_today(ctx)}", **p.values}
        target = ctx.new_file(f"{p.name or template.stem}.docx")
        done = await asyncio.to_thread(word.complete_template, template, target, values)
        files = [ctx.rel(target)]
        if p.also_pdf:
            files.append(ctx.rel(await asyncio.to_thread(convert, target, "pdf", ctx.outdir)))
        return NodeResult({"file": files[0], "files": files, "filled": done.filled})

    async def verify(self, p: GenerateParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        left = word.template_fields(ctx.path(result.output["file"]))
        return [Check("no placeholder is left in the document", not left, left or None)]


def _today(ctx: StepContext) -> str:
    from datetime import date

    return f"{date.fromisoformat(ctx.scope['today']):%d %B %Y}" if ctx.scope.get("today") else ""


class ConvertParams(FileParams):
    to: Literal["pdf", "docx", "xlsx", "pptx"] = "pdf"


@register
class ConvertDocument(Node[ConvertParams]):
    type, title, category = "document.convert", "Convert a file", "Office"
    description = "Converts between Office formats and PDF with LibreOffice"
    application, level, scopes = "LibreOffice", Level.PREPARE, (Scope.FILES_READ, Scope.FILES_WRITE)
    params = ConvertParams
    outputs = {"file": "The new file"}
    typical_seconds = 6

    async def run(self, p: ConvertParams, ctx: StepContext) -> NodeResult:
        return NodeResult({"file": ctx.rel(await asyncio.to_thread(convert, ctx.path(p.file), p.to, ctx.outdir))})
