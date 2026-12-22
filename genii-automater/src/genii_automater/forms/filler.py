"""Writes values into a copy of a form file, then reads the copy back to prove they are there."""

from __future__ import annotations

import re
import shutil
from pathlib import Path
from typing import Any

import pymupdf
from pydantic import BaseModel, Field

from ..core.errors import ValidationFailed
from .adapt import truthy
from .schemas import FieldType, FormField, FormSchema


class FillResult(BaseModel):
    path: str
    filled: list[str] = Field(default_factory=list)
    mismatches: list[dict[str, Any]] = Field(default_factory=list)

    @property
    def verified(self) -> bool:
        return not self.mismatches


def fill_file(form: FormSchema, original: Path, target: Path, values: dict[str, Any]) -> FillResult:
    if target.resolve() == original.resolve():
        raise ValidationFailed("a form is never filled in place; choose a different output file")
    target.parent.mkdir(parents=True, exist_ok=True)
    writers = {"pdf": _fill_pdf, "pdf_flat": _fill_flat_pdf, "xlsx": _fill_xlsx, "docx": _fill_docx}
    if form.source_type not in writers:
        raise ValidationFailed(f"{form.source_type} forms are completed in a browser, not as a file")
    known = {f.name: f for f in form.fields}
    if unknown := set(values) - set(known):
        raise ValidationFailed(f"the form has no field named {', '.join(sorted(unknown))}")
    chosen = {known[k].name: (known[k], v) for k, v in values.items() if v is not None}
    actual = writers[form.source_type](original, target, chosen)
    result = FillResult(path=str(target), filled=list(chosen))
    for name, (field, wanted) in chosen.items():
        if not _same(field, wanted, actual.get(name)):
            result.mismatches.append({"field": name, "expected": wanted, "found": actual.get(name)})
    return result


def _same(field: FormField, wanted: Any, found: Any) -> bool:
    if field.type == FieldType.CHECKBOX:
        return bool(truthy(wanted)) == bool(found)

    def norm(v: Any) -> str:
        return re.sub(r"\s+", "", str(v if v is not None else "")).lower()

    return norm(wanted) == norm(found) or (_num(wanted) is not None and _num(wanted) == _num(found))


def _num(v: Any) -> float | None:
    try:
        return round(float(str(v).replace(",", "")), 4)
    except (TypeError, ValueError):
        return None


Chosen = dict[str, tuple[FormField, Any]]


def _fill_pdf(original: Path, target: Path, chosen: Chosen) -> dict[str, Any]:
    with pymupdf.open(original) as pdf:
        for page in pdf:
            for w in page.widgets() or []:
                if w.field_name not in chosen:
                    continue
                field, value = chosen[w.field_name]
                if field.type == FieldType.CHECKBOX:
                    w.field_value = bool(truthy(value))
                elif field.type == FieldType.RADIO:
                    if str(w.on_state()) != str(value):
                        continue
                    w.field_value = True
                else:
                    w.field_value = str(value)
                w.update()
        pdf.save(target, garbage=3, deflate=True)
    found: dict[str, Any] = {}
    with pymupdf.open(target) as pdf:
        for page in pdf:
            for w in page.widgets() or []:
                if w.field_name not in chosen:
                    continue
                kind = chosen[w.field_name][0].type
                on = w.field_value not in (None, "", "Off", False)
                if kind == FieldType.CHECKBOX:
                    found[w.field_name] = on
                elif kind == FieldType.RADIO:
                    if on and str(w.field_value) in (str(w.on_state()), "True"):
                        found[w.field_name] = w.on_state()
                else:
                    found[w.field_name] = w.field_value
    return found


def _fill_flat_pdf(original: Path, target: Path, chosen: Chosen) -> dict[str, Any]:
    with pymupdf.open(original) as pdf:
        for field, value in chosen.values():
            rect = pymupdf.Rect(field.locator["rect"])
            page = pdf[field.locator["page"]]
            text = "Yes" if value is True else "No" if value is False else str(value)
            if rect.height > 26:
                left = page.insert_textbox(rect + (3, 2, -3, -2), text, fontsize=9.5, fontname="helv")
                if left < 0:
                    raise ValidationFailed(f"{field.label}: the text does not fit in the space on the form")
            else:
                size = 10.0
                while pymupdf.get_text_length(text, fontsize=size) > rect.width - 4 and size > 6:
                    size -= 0.5
                if pymupdf.get_text_length(text, fontsize=size) > rect.width:
                    raise ValidationFailed(f"{field.label}: the text does not fit in the space on the form")
                page.insert_text((rect.x0 + 3, rect.y1 - 3.5), text, fontsize=size, fontname="helv")
        pdf.save(target, garbage=3, deflate=True)
    found = {}
    with pymupdf.open(target) as pdf:
        for name, (field, value) in chosen.items():
            page = pdf[field.locator["page"]]
            seen = page.get_text("text", clip=pymupdf.Rect(field.locator["rect"]) + (-3, -5, 6, 5))
            text = "Yes" if value is True else "No" if value is False else str(value)
            present = re.sub(r"[\s_.]+", "", text).lower() in re.sub(r"[\s_.]+", "", seen).lower()
            found[name] = value if present else seen.strip()
    return found


def _fill_xlsx(original: Path, target: Path, chosen: Chosen) -> dict[str, Any]:
    from openpyxl import load_workbook

    from ..office.excel import set_cell

    wb = load_workbook(original)
    for field, value in chosen.values():
        typed: Any = value
        if field.type in (FieldType.NUMBER, FieldType.INTEGER, FieldType.CURRENCY, FieldType.PERCENTAGE):
            typed = float(value) if "." in str(value) else int(value)
        set_cell(wb[field.locator["sheet"]][field.locator["cell"]], typed)
    wb.save(target)
    check = load_workbook(target)
    return {n: check[f.locator["sheet"]][f.locator["cell"]].value for n, (f, _) in chosen.items()}


def _replace_in_paragraph(paragraph: Any, needle: str, text: str) -> bool:
    """Replace text that may be split over several runs, keeping the first run's formatting."""
    full = "".join(r.text for r in paragraph.runs)
    at = full.find(needle)
    if at < 0:
        return False
    end, pos, placed = at + len(needle), 0, False
    for run in paragraph.runs:
        start, stop = pos, pos + len(run.text)
        pos = stop
        if stop <= at or start >= end:
            continue
        before = run.text[: max(0, at - start)]
        after = run.text[end - start :] if stop > end else ""
        run.text = before + ("" if placed else text) + after
        placed = True
    return True


def docx_paragraphs(d: Any) -> list[Any]:
    """Every paragraph in the document: body, tables (nested too), headers and footers."""
    out = list(d.paragraphs)

    def tables(items: Any) -> None:
        for t in items:
            for row in t.rows:
                for cell in row.cells:
                    out.extend(cell.paragraphs)
                    tables(cell.tables)

    tables(d.tables)
    for s in d.sections:
        for part in (s.header, s.footer):
            out.extend(part.paragraphs)
            tables(part.tables)
    return out


def replace_placeholders(d: Any, mapping: dict[str, str]) -> set[str]:
    """Fill ``{{ token }}`` markers. One pass per paragraph, so inserted text is never expanded again."""
    from .recognizer import PLACEHOLDER

    done: set[str] = set()
    for p in docx_paragraphs(d):
        text = "".join(r.text for r in p.runs)
        for m in reversed(list(PLACEHOLDER.finditer(text))):
            if m[1] in mapping and _replace_span(p, m.start(), m.end(), mapping[m[1]]):
                done.add(m[1])
    return done


def _replace_span(paragraph: Any, at: int, end: int, text: str) -> bool:
    pos, placed = 0, False
    for run in paragraph.runs:
        start, stop = pos, pos + len(run.text)
        pos = stop
        if stop <= at or start >= end:
            continue
        before = run.text[: max(0, at - start)]
        after = run.text[end - start :] if stop > end else ""
        run.text = before + ("" if placed else text) + after
        placed = True
    return placed


def _fill_docx(original: Path, target: Path, chosen: Chosen) -> dict[str, Any]:
    from docx import Document
    from docx.oxml.ns import qn

    shutil.copy2(original, target)
    d = Document(str(target))
    body = [b for b in d.iter_inner_content() if not hasattr(b, "rows")]
    tokens = {}
    for field, value in chosen.values():
        loc, text = field.locator, "Yes" if value is True else "No" if value is False else str(value)
        if loc["kind"] == "table_cell":
            cell = d.tables[loc["table"]].rows[loc["row"]].cells[loc["col"]]
            cell.paragraphs[0].add_run(text)
        elif loc["kind"] == "blank":
            _replace_in_paragraph(body[loc["paragraph"]], loc["blank"], text)
        elif loc["kind"] == "placeholder":
            tokens[loc["token"]] = text
        elif loc["kind"] == "sdt":
            _set_sdt(d, loc["tag"], text, qn)
    replace_placeholders(d, tokens)
    d.save(str(target))

    check = Document(str(target))
    check_body = [b for b in check.iter_inner_content() if not hasattr(b, "rows")]
    everything = "\n".join(p.text for p in docx_paragraphs(check))
    found: dict[str, Any] = {}
    for name, (field, value) in chosen.items():
        loc, text = field.locator, "Yes" if value is True else "No" if value is False else str(value)
        if loc["kind"] == "table_cell":
            seen = check.tables[loc["table"]].rows[loc["row"]].cells[loc["col"]].text
        elif loc["kind"] == "blank":
            seen = text if text in check_body[loc["paragraph"]].text else ""
        elif loc["kind"] == "sdt":
            seen = _get_sdt(check, loc["tag"], qn)
        else:
            seen = text if text in everything and f"{{{{{loc['token']}}}}}" not in everything else ""
        found[name] = value if seen == text else seen
    return found


def _sdt(d: Any, tag: str, qn: Any) -> Any:
    for sdt in d.element.body.iter(qn("w:sdt")):
        for key in ("w:tag", "w:alias"):
            node = sdt.find(f"{qn('w:sdtPr')}/{qn(key)}")
            if node is not None and node.get(qn("w:val")) == tag:
                return sdt.find(qn("w:sdtContent"))
    return None


def _set_sdt(d: Any, tag: str, text: str, qn: Any) -> None:
    content = _sdt(d, tag, qn)
    if content is None:
        return
    nodes = list(content.iter(qn("w:t")))
    for i, node in enumerate(nodes):
        node.text = text if i == 0 else ""


def _get_sdt(d: Any, tag: str, qn: Any) -> str:
    content = _sdt(d, tag, qn)
    return "".join(t.text or "" for t in content.iter(qn("w:t"))) if content is not None else ""
