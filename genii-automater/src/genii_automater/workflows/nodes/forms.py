"""Recognising, mapping, completing and checking forms held in files."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from pydantic import Field, model_validator

from ...core.errors import ValidationFailed
from ...documents.provenance import Provenance
from ...documents.values import json_value
from ...forms.engine import FormEngine
from ...forms.filler import fill_file
from ...forms.recognizer import recognise_file
from ...forms.schemas import FieldOption, FieldType, FormDraft, FormField, FormSchema, SourceRecord
from ...forms.sources import load_source, merge_records, record_from_dict
from ...office import pdf
from ...security.isolation import sha256_file
from ...security.permissions import Level, Scope
from .base import Check, NeedInput, Node, NodeResult, Params, StepContext, register


class FormFileParams(Params):
    file: str


@register
class AnalyseForm(Node[FormFileParams]):
    type, title, category = "form.analyse", "Read a form", "Forms"
    description = "Finds the fields of a PDF, Word or Excel form: labels, types, rules and conditions"
    application, scopes = "Forms", (Scope.FILES_READ, Scope.DOCUMENTS)
    params = FormFileParams
    outputs = {"form": "Structure of the form", "fields": "How many fields", "required": "How many are required"}

    async def run(self, p: FormFileParams, ctx: StepContext) -> NodeResult:
        form = await asyncio.to_thread(recognise_file, ctx.path(p.file))
        return NodeResult(
            {
                "form": form.model_dump(mode="json"),
                "fields": len(form.fields),
                "required": sum(f.required for f in form.fields),
            }
        )


class SourceParams(Params):
    """Where the information for a form comes from."""

    sources: list[str] = Field(default_factory=list, description="Approved files such as a company workbook")
    record: dict[str, Any] = Field(default_factory=dict, description="Values from an earlier step")
    subject: str = Field("", description="Which record to use when a source holds several")
    ask: bool = Field(True, description="Ask a person about anything missing, unclear or contradictory")

    @model_validator(mode="after")
    def _some_source(self) -> SourceParams:
        if not self.sources and not self.record:
            raise ValueError("give at least one source file or a record")
        return self


def gather(p: SourceParams, ctx: StepContext) -> SourceRecord:
    records = [record_from_dict(p.record)] if p.record else []
    for path in ctx.paths(p.sources):
        found = load_source(path)
        if len(found) > 1:
            wanted = [r for r in found if p.subject and p.subject.lower() in r.name.lower()]
            if len(wanted) != 1:
                raise ValidationFailed(
                    f"{path.name} holds {len(found)} records; say which one to use",
                    records=[r.name for r in found[:20]],
                )
            found = wanted
        records += found
    return merge_records(records)


def engine_for(ctx: StepContext) -> FormEngine:
    s = ctx.runtime.settings
    return FormEngine(
        auto_accept=s.auto_accept_confidence, review=s.review_confidence, similarity=ctx.runtime.label_matcher
    )


def questions(draft: FormDraft) -> list[dict[str, Any]]:
    """One question for each field that only a person can settle, with what GENII found so far."""
    out = []
    for m in draft.needs_input:
        f = draft.form.field(m.field)
        assert f is not None
        # An issue that only repeats the reason of the mapping adds nothing.
        problems = [i.message.removeprefix(f"{f.label}: ") for i in draft.issues if i.field == m.field]
        why = [w for w in [m.reason, *(p for p in problems if not m.reason or m.reason not in p)] if w]
        out.append({
            "name": f.name, "label": f.label, "type": _question_type(f), "required": f.required and m.status != "review", "section": f.section,
            "options": [o.model_dump() for o in f.options], "status": m.status, "reason": "; ".join(why),
            "found": m.raw_value if m.raw_value is not None else m.value, "confidence": m.confidence, "source": m.source.describe() if m.source else "",
            "alternatives": m.alternatives, "help": f.help,
        })  # fmt: skip
    return out


def _question_type(f: FormField) -> str:
    kind = str(f.type)
    if f.options:
        return "select"
    return kind if kind in ("date", "number", "integer", "currency", "multiline", "checkbox") else "text"


def summary_rows(draft: FormDraft) -> list[dict[str, Any]]:
    """The completed form as an approver reads it: label, value, origin and confidence."""
    rows = []
    for m in draft.mappings:
        f = draft.form.field(m.field)
        if m.status == "not_applicable":
            continue
        value = m.value
        if f and f.options and value is not None:
            value = next((o.label for o in f.options if o.value == str(value)), value)
        if isinstance(value, str) and f and str(f.type) == "file":
            value = Path(value).name
        rows.append({
            "field": m.field, "label": m.label, "value": value, "status": m.status, "confidence": m.confidence, "section": f.section if f else "",
            "source": m.source.describe() if m.source else "", "source_key": m.source_key, "reason": m.reason, "required": bool(f and f.required),
        })  # fmt: skip
    return rows


def attestations(draft: FormDraft) -> list[dict[str, Any]]:
    out = []
    for m in draft.attestations:
        f = draft.form.field(m.field)
        out.append(
            {
                "field": m.field,
                "wording": m.label,
                "required": bool(f and f.required),
                "type": str(f.type) if f else "checkbox",
            }
        )
    return out


def learn_choices(draft: FormDraft, first: FormDraft, ctx: StepContext) -> dict[str, str]:
    """When a person's answer equals one of the offered sources, that source is the right one for this label."""
    from ...forms.ontology import normalise

    learned = {}
    answered = {m.field: m for m in draft.mappings if m.source and m.source.method == "user"}
    for m in first.mappings:
        chosen = answered.get(m.field)
        if chosen is None:
            continue
        options = [(m.source_key, m.raw_value), *[(a.get("source_key"), a.get("value")) for a in m.alternatives]]
        for key, value in options:
            if key and value is not None and str(value).strip().lower() == str(chosen.raw_value).strip().lower():
                learned[normalise(m.label)] = normalise(str(key))
                break
    return learned


async def prepare_draft(form: FormSchema, p: SourceParams, ctx: StepContext) -> FormDraft:
    """Map and validate, asking a person for what cannot be settled from the sources."""
    record = await asyncio.to_thread(gather, p, ctx)
    engine = engine_for(ctx)
    known = ctx.runtime.memory.mappings(ctx.org_id, ctx.project_id)
    first = engine.prepare(form, record, approved_mappings=known)
    draft = engine.prepare(form, record, provided=ctx.answers, approved_mappings=known) if ctx.answers else first
    open_questions = [
        q for q in questions(draft) if q["name"] not in ctx.answers or q["required"] or q["status"] == "review"
    ]
    blocking = [q for q in open_questions if q["required"] or q["status"] in ("review", "conflict")]
    if blocking and p.ask and not ctx.test_mode:
        raise NeedInput(
            f"{form.form_name}: {len(blocking)} {'answer is' if len(blocking) == 1 else 'answers are'} needed", blocking,
            {"form": form.form_name, "filled": sum(m.status == "mapped" for m in draft.mappings), "total": len(form.fields)},
        )  # fmt: skip
    if ctx.answers:
        if learned := learn_choices(draft, first, ctx):
            ctx.runtime.memory.learn_mappings(
                ctx.org_id, ctx.project_id, learned, f"chosen by a person in run {ctx.execution_id}"
            )
        for m in draft.mappings:
            if m.source and m.source.method == "user":
                m.source = Provenance(method="user", document="answer from a person")
    return draft


class FillFormParams(SourceParams):
    form: str = Field(description="The blank form")


@register
class FillForm(Node[FillFormParams]):
    type, title, category = "form.fill", "Complete a form", "Forms"
    description = "Fills a copy of a form from approved sources and checks every field. Declarations and signatures are left for a person"
    application, level, scopes = "Forms", Level.PREPARE, (Scope.FORMS_PREPARE, Scope.FILES_READ, Scope.FILES_WRITE)
    params = FillFormParams
    outputs = {
        "file": "The completed copy",
        "ready": "Whether everything but declarations is complete",
        "values": "Values by field",
        "review": "Each field with value, source and confidence",
        "issues": "What needs attention",
        "attestations": "Declarations only a person can give",
    }
    typical_seconds = 6

    async def run(self, p: FillFormParams, ctx: StepContext) -> NodeResult:
        path = ctx.path(p.form)
        form = await asyncio.to_thread(recognise_file, path)
        draft = await prepare_draft(form, p, ctx)
        target = ctx.new_file(f"{path.stem} - {draft.subject}{path.suffix}")
        done = await asyncio.to_thread(fill_file, form, path, target, draft.values)
        extra = []
        if target.suffix == ".pdf":
            extra.append(
                ctx.rel(
                    await asyncio.to_thread(pdf.render_page, target, ctx.new_file(f"{target.stem}.png", "previews"))
                )
            )
        output = {
            "file": ctx.rel(target), "ready": draft.ready, "subject": draft.subject, "values": draft.values, "review": summary_rows(draft),
            "issues": [i.model_dump() for i in draft.issues], "attestations": attestations(draft), "confidence": draft.confidence,
            "mismatches": done.mismatches, "previews": extra, "fields": len(form.fields), "completed": len(draft.values),
        }  # fmt: skip
        ctx.runtime.record_document(ctx, target, sha256_file(target), "form", draft.confidence, {"form": form.form_name, "subject": draft.subject}, "completed" if draft.ready else "incomplete", kind="form")  # fmt: skip
        return NodeResult(output)

    async def verify(self, p: FillFormParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        o = result.output
        original = ctx.path(p.form)
        return [
            Check(
                "every value read back from the file is the value entered", not o["mismatches"], o["mismatches"] or None
            ),
            Check("the blank form was not changed", original != ctx.path(o["file"]) and original.exists()),
        ]


class RecordField(Params):
    name: str
    label: str = ""
    type: str = "text"
    required: bool = False
    options: list[str] = Field(default_factory=list)


class RecordParams(SourceParams):
    fields: list[RecordField] = Field(
        min_length=1, description="The fields the receiving application or template expects"
    )
    name: str = "Record"


@register
class PrepareRecord(Node[RecordParams]):
    type, title, category = "record.prepare", "Map and check a record", "Data"
    description = "Maps a record from any source to the fields another application expects, and checks every value"
    application, scopes = "Forms", (Scope.FILES_READ, Scope.DOCUMENTS)
    params = RecordParams
    outputs = {
        "record": "Values under the expected names",
        "review": "Each field with value, source and confidence",
        "issues": "What needs attention",
        "ready": "Whether every check passed",
    }
    typical_seconds = 1

    async def run(self, p: RecordParams, ctx: StepContext) -> NodeResult:
        fields = [
            FormField(
                name=f.name, label=f.label or f.name.replace("_", " ").capitalize(), type=FieldType(f.type), required=f.required,
                options=[FieldOption(value=o, label=o) for o in f.options],
            )
            for f in p.fields
        ]  # fmt: skip
        form = FormSchema(form_name=p.name, source="workflow", source_type="html", fields=fields)
        draft = await prepare_draft(form, p, ctx)
        record = {f.name: draft.values.get(f.name) for f in fields if draft.values.get(f.name) is not None}
        return NodeResult({
            "record": record, "subject": draft.subject, "review": summary_rows(draft), "issues": [i.model_dump() for i in draft.issues],
            "ready": draft.ready, "confidence": draft.confidence,
        })  # fmt: skip

    async def verify(self, p: RecordParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        missing = [f.name for f in p.fields if f.required and result.output["record"].get(f.name) in (None, "")]
        return [
            Check(
                "every required field has a valid value",
                result.output["ready"] and not missing,
                missing or result.output["issues"] or None,
            )
        ]


class RecordsParams(Params):
    file: str = Field(description="Excel, CSV or JSON file with one record per row")
    limit: int = Field(500, ge=1, le=5000)


@register
class ReadRecords(Node[RecordsParams]):
    type, title, category = "record.read", "Read records", "Data"
    description = "Reads the records in a spreadsheet, CSV or JSON file"
    application, scopes = "Files", (Scope.FILES_READ,)
    params = RecordsParams
    outputs = {"records": "Records", "count": "How many"}

    async def run(self, p: RecordsParams, ctx: StepContext) -> NodeResult:
        found = await asyncio.to_thread(load_source, ctx.path(p.file))
        if len(found) > p.limit:
            raise ValidationFailed(f"the file holds {len(found)} records; the limit is {p.limit}")
        records = [{v.key: json_value(v.value) for v in r.values} for r in found]
        return NodeResult({"records": records, "names": [r.name for r in found], "count": len(records)})
