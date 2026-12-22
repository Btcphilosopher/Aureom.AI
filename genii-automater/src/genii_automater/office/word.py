"""Word automation: reports, templates, tables, comparison, metadata and batch production."""

from __future__ import annotations

import difflib
from pathlib import Path
from typing import Any

from docx import Document
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Cm, Pt, RGBColor
from pydantic import BaseModel, Field

from ..core.errors import ValidationFailed
from .report import Report, cell_text, is_numeric

_INK = RGBColor(0x19, 0x19, 0x19)
_MUTED = RGBColor(0x5A, 0x64, 0x70)


def _shade(cell: Any, color: str) -> None:
    props = cell._tc.get_or_add_tcPr()
    shd = OxmlElement("w:shd")
    shd.set(qn("w:val"), "clear")
    shd.set(qn("w:color"), "auto")
    shd.set(qn("w:fill"), color)
    props.append(shd)


def _borders(table: Any, *, inside: bool = True) -> None:
    props = table._tbl.tblPr
    borders = OxmlElement("w:tblBorders")
    for edge in ("top", "bottom", *(("insideH",) if inside else ())):
        el = OxmlElement(f"w:{edge}")
        for key, value in (("val", "single"), ("sz", "4"), ("space", "0"), ("color", "D3D9E0")):
            el.set(qn(f"w:{key}"), value)
        borders.append(el)
    props.append(borders)


def _repeat_header(row: Any) -> None:
    props = row._tr.get_or_add_trPr()
    el = OxmlElement("w:tblHeader")
    el.set(qn("w:val"), "true")
    props.append(el)


def add_table(doc: Any, rows: list[list[Any]], caption: str = "") -> Any:
    if not rows:
        return None
    width = max(len(r) for r in rows)
    table = doc.add_table(rows=len(rows), cols=width)
    table.alignment = WD_TABLE_ALIGNMENT.LEFT
    _borders(table)
    numeric = [
        len(rows) > 1 and all(is_numeric(r[c]) or r[c] in (None, "") for r in rows[1:] if c < len(r))
        for c in range(width)
    ]
    for i, row in enumerate(rows):
        for j in range(width):
            cell = table.cell(i, j)
            p = cell.paragraphs[0]
            p.paragraph_format.space_after = p.paragraph_format.space_before = Pt(2.5)
            run = p.add_run(cell_text(row[j]) if j < len(row) else "")
            run.font.size = Pt(9)
            if numeric[j]:
                p.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            if i == 0:
                run.bold = True
                _shade(cell, "EEF1F5")
    _repeat_header(table.rows[0])
    if caption:
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(3)
        r = p.add_run(caption)
        r.font.size, r.font.color.rgb = Pt(8.5), _MUTED
    else:
        doc.add_paragraph().paragraph_format.space_after = Pt(2)
    return table


def render_docx(report: Report, path: Path) -> Path:
    if path.exists():
        raise ValidationFailed(f"{path.name} already exists; outputs never overwrite existing files")
    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Cm(21), Cm(29.7)
    section.left_margin = section.right_margin = Cm(2.2)
    section.top_margin = section.bottom_margin = Cm(2)
    base = doc.styles["Normal"]
    base.font.name, base.font.size = "Calibri", Pt(10.5)
    base.paragraph_format.space_after, base.paragraph_format.line_spacing = Pt(7), 1.12
    for level, size in ((1, 15), (2, 12.5), (3, 11)):
        style = doc.styles[f"Heading {level}"]
        style.font.name, style.font.size, style.font.color.rgb, style.font.bold = "Calibri", Pt(size), _INK, True
        style.paragraph_format.space_before, style.paragraph_format.space_after = Pt(14), Pt(5)
        fonts = style.element.get_or_add_rPr().get_or_add_rFonts()
        for attr in ("asciiTheme", "hAnsiTheme", "eastAsiaTheme", "cstheme"):
            fonts.attrib.pop(qn(f"w:{attr}"), None)
        fonts.set(qn("w:ascii"), "Calibri")
        fonts.set(qn("w:hAnsi"), "Calibri")
    doc.core_properties.title, doc.core_properties.author = report.title, report.author

    p = doc.add_paragraph()
    p.paragraph_format.space_after = Pt(2)
    run = p.add_run(report.title)
    run.bold, run.font.size = True, Pt(22)
    if report.subtitle:
        p = doc.add_paragraph()
        run = p.add_run(report.subtitle)
        run.font.size, run.font.color.rgb = Pt(11), _MUTED
    for b in report.blocks:
        if b.kind == "heading":
            doc.add_heading(b.text, level=min(max(b.level, 1), 3))
        elif b.kind == "paragraph":
            doc.add_paragraph(b.text)
        elif b.kind == "bullets":
            for item in b.items:
                doc.add_paragraph(item, style="List Bullet").paragraph_format.space_after = Pt(3)
        elif b.kind == "table":
            add_table(doc, b.rows, b.caption)
        elif b.kind == "image":
            doc.add_picture(b.path, width=Cm(16))
            doc.paragraphs[-1].paragraph_format.keep_with_next = bool(b.caption)
            _alt_text(doc, b.caption or "Chart")
            if b.caption:
                r = doc.add_paragraph().add_run(b.caption)
                r.font.size, r.font.color.rgb = Pt(8.5), _MUTED
        elif b.kind == "metrics":
            _metrics(doc, b.metrics)
        elif b.kind == "page_break":
            doc.add_paragraph().add_run().add_break(WD_BREAK.PAGE)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(path))
    return path


def _alt_text(doc: Any, text: str) -> None:
    props = list(doc.element.body.iter(qn("wp:docPr")))
    if props:
        props[-1].set("descr", text)


def _metrics(doc: Any, pairs: list[tuple[str, str]]) -> None:
    table = doc.add_table(rows=2, cols=len(pairs))
    _borders(table, inside=False)
    for j, (label, value) in enumerate(pairs):
        top, bottom = table.cell(0, j).paragraphs[0], table.cell(1, j).paragraphs[0]
        top.paragraph_format.space_before, top.paragraph_format.space_after = Pt(5), Pt(0)
        bottom.paragraph_format.space_after = Pt(5)
        r = top.add_run(label)
        r.font.size, r.font.color.rgb = Pt(8.5), _MUTED
        r = bottom.add_run(value)
        r.bold, r.font.size = True, Pt(15)
    doc.add_paragraph().paragraph_format.space_after = Pt(2)


class TemplateResult(BaseModel):
    path: str
    filled: list[str]
    missing: list[str] = Field(default_factory=list)


def template_fields(path: Path) -> list[str]:
    from ..forms.recognizer import recognise_docx

    return [f.locator["token"] for f in recognise_docx(path).fields if f.locator["kind"] == "placeholder"]


def complete_template(
    template: Path, target: Path, values: dict[str, Any], *, allow_missing: bool = False
) -> TemplateResult:
    """Fill a ``{{ token }}`` template. A missing value stops the job; it is never left out silently."""
    from ..forms.filler import replace_placeholders

    if target.exists():
        raise ValidationFailed(f"{target.name} already exists; outputs never overwrite existing files")
    tokens = template_fields(template)
    text = {k: cell_text(v) if not isinstance(v, int) else str(v) for k, v in values.items() if v not in (None, "")}
    missing = [t for t in tokens if t not in text]
    if missing and not allow_missing:
        raise ValidationFailed(f"{template.name} needs values for: {', '.join(missing)}", missing=missing)
    doc = Document(str(template))
    done = replace_placeholders(doc, text)
    target.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(target))
    return TemplateResult(path=str(target), filled=sorted(done), missing=missing)


def batch_from_template(
    template: Path, outdir: Path, records: list[dict[str, Any]], name_key: str
) -> list[TemplateResult]:
    from ..security.isolation import safe_filename, unique_path

    out = []
    for i, record in enumerate(records, start=1):
        stem = safe_filename(str(record.get(name_key) or f"document {i}"))
        out.append(complete_template(template, unique_path(outdir / f"{template.stem} - {stem}.docx"), record))
    return out


def docx_metadata(path: Path) -> dict[str, Any]:
    d = Document(str(path))
    props = d.core_properties
    words = sum(len(p.text.split()) for p in d.paragraphs)
    return {
        "title": props.title, "author": props.author, "last_modified_by": props.last_modified_by,
        "created": props.created.isoformat() if props.created else None,
        "modified": props.modified.isoformat() if props.modified else None,
        "paragraphs": len(d.paragraphs), "tables": len(d.tables), "words": words,
    }  # fmt: skip


def compare_docx(a: Path, b: Path) -> list[dict[str, Any]]:
    """Paragraph-level differences, with word-level detail for edited paragraphs."""
    from ..forms.filler import docx_paragraphs

    left = [p.text for p in docx_paragraphs(Document(str(a))) if p.text.strip()]
    right = [p.text for p in docx_paragraphs(Document(str(b))) if p.text.strip()]
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
        if tag == "equal":
            continue
        entry: dict[str, Any] = {"change": tag, "before": left[i1:i2], "after": right[j1:j2]}
        if tag == "replace" and i2 - i1 == j2 - j1 == 1:
            x, y = left[i1].split(), right[j1].split()
            entry["words"] = [
                {"removed": " ".join(x[a1:a2]), "added": " ".join(y[b1:b2])}
                for t, a1, a2, b1, b2 in difflib.SequenceMatcher(None, x, y, autojunk=False).get_opcodes()
                if t != "equal"
            ]
        out.append(entry)
    return out
