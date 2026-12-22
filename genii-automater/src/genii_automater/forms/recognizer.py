"""Form recognition: HTML, live pages, PDF (interactive and flat), Excel and Word."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pymupdf
from bs4 import BeautifulSoup, Tag

from ..core.errors import ValidationFailed
from ..documents.layout import Word
from .ontology import is_attestation, type_from_label
from .schemas import Condition, FieldOption, FieldType, FormField, FormSchema

_REQUIRED_MARK = re.compile(r"\*|\(required\)|\brequired\b", re.I)
_LABEL_CLEAN = re.compile(r"\s*(\*|\(required\)|\(optional\))\s*|\s*:\s*$", re.I)
_DATE_HINT = re.compile(r"\b(d{1,2}[/.-]m{1,4}[/.-]y{2,4}|m{1,2}[/.-]d{1,2}[/.-]y{2,4}|y{4}-m{2}-d{2})\b", re.I)


def clean_label(text: str) -> str:
    return re.sub(r"\s+", " ", _LABEL_CLEAN.sub(" ", text)).strip(" :")


def _snake(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_")[:60] or "field"


def _infer(kind: FieldType, label: str) -> FieldType:
    if kind != FieldType.TEXT:
        return kind
    return type_from_label(label) or FieldType.TEXT


# --- HTML ----------------------------------------------------------------------------------------

_HTML_TYPES = {
    "email": FieldType.EMAIL, "tel": FieldType.PHONE, "url": FieldType.URL, "date": FieldType.DATE,
    "number": FieldType.NUMBER, "range": FieldType.NUMBER, "checkbox": FieldType.CHECKBOX, "radio": FieldType.RADIO,
    "file": FieldType.FILE, "password": FieldType.PASSWORD, "textarea": FieldType.MULTILINE, "select": FieldType.SELECT,
}  # fmt: skip
IGNORED_INPUTS = {"hidden", "submit", "button", "reset", "image"}


def fields_from_raw(raw: list[dict[str, Any]], *, page: int = 1) -> list[FormField]:
    """Build fields from control descriptions (static HTML parser or the live-page inspector)."""
    fields: list[FormField] = []
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in raw:
        if r["type"] in ("radio", "checkbox") and r.get("name"):
            groups.setdefault((r["type"], r["name"]), []).append(r)
    done: set[tuple[str, str]] = set()
    for r in raw:
        key = (r["type"], r.get("name") or "")
        members = groups.get(key, [])
        if r["type"] == "radio" or (r["type"] == "checkbox" and len(members) > 1):
            if key in done:
                continue
            done.add(key)
            label = clean_label(r.get("group") or r["name"] or r["label"])
            kind = FieldType.RADIO if r["type"] == "radio" else FieldType.MULTISELECT
            fields.append(
                FormField(
                    name=r["name"],
                    label=label,
                    type=kind,
                    required=any(m["required"] for m in members) or bool(_REQUIRED_MARK.search(r.get("group") or "")),
                    options=[
                        FieldOption(value=m["value"] or m["label"], label=clean_label(m["label"])) for m in members
                    ],
                    section=r.get("section", ""),
                    page=page,
                    hidden=not r.get("visible", True),
                    condition=_condition(r),
                    attestation=is_attestation(label, kind),
                    current_value=next((m["value"] for m in members if m.get("checked")), None),
                    locator={"kind": r["type"], "name": r["name"]},
                )
            )
            continue
        label_text = r.get("label") or r.get("placeholder") or r.get("name") or r.get("id") or "unlabelled field"
        label = clean_label(label_text)
        kind = _infer(_HTML_TYPES.get(r["type"], FieldType.TEXT), label)
        if r["type"] == "select" and r.get("multiple"):
            kind = FieldType.MULTISELECT
        if kind == FieldType.NUMBER:
            hinted = type_from_label(label)
            kind = hinted if hinted in (FieldType.CURRENCY, FieldType.INTEGER, FieldType.PERCENTAGE) else kind
        date_format = None
        if kind == FieldType.DATE and r["type"] != "date":
            hint = _DATE_HINT.search(f"{r.get('placeholder', '')} {r.get('help', '')} {label_text}")
            date_format = hint.group() if hint else None
        fields.append(
            FormField(
                name=r.get("name") or r.get("id") or _snake(label),
                label=label,
                type=kind,
                required=bool(r["required"] or _REQUIRED_MARK.search(label_text)),
                options=[
                    FieldOption(value=o["value"], label=o["label"].strip())
                    for o in r.get("options", [])
                    if o["value"] not in ("", None)
                ],
                pattern=r.get("pattern") or None,
                minimum=r.get("min") or None,
                maximum=r.get("max") or None,
                min_length=r.get("minlength") or None,
                max_length=r.get("maxlength") or None,
                accept=r.get("accept") or None,
                date_format=date_format,
                placeholder=r.get("placeholder") or "",
                help=r.get("help") or "",
                section=r.get("section", ""),
                page=page,
                hidden=not r.get("visible", True),
                condition=_condition(r),
                attestation=is_attestation(label, kind),
                read_only=bool(r.get("readonly")),
                current_value=r.get("value") or None,
                locator={"kind": "control", "name": r.get("name"), "id": r.get("id"), "label": label_text.strip(),
                         "type": r["type"]},
            )
        )  # fmt: skip
    return fields


def _condition(r: dict[str, Any]) -> Condition | None:
    rule = r.get("condition")
    if not rule:
        return None
    field, _, wanted = rule.partition("=")
    return Condition(field=field.strip(), values=[v.strip() for v in wanted.split("|") if v.strip()])


def _html_label(soup: BeautifulSoup, el: Tag) -> str:
    if refs := el.get("aria-labelledby"):
        ids = refs if isinstance(refs, list) else str(refs).split()
        text = " ".join(t.get_text(" ", strip=True) for i in ids if (t := soup.find(id=i)))
        if text:
            return text
    if aria := el.get("aria-label"):
        return str(aria)
    if (ident := el.get("id")) and (label := soup.find("label", attrs={"for": ident})):
        return label.get_text(" ", strip=True)
    if parent := el.find_parent("label"):
        return " ".join(
            t.strip() for t in parent.find_all(string=True) if not t.find_parent(["select", "textarea"])
        ).strip()
    previous = el.find_previous(string=True)
    if previous and el.parent and previous.find_parent() in (el.parent, *el.parent.find_all(recursive=False)):
        return previous.strip()
    return ""


def recognise_html(html: str, *, name: str, source: str) -> FormSchema:
    soup = BeautifulSoup(html, "html.parser")
    raw = []
    for el in soup.find_all(["input", "select", "textarea"]):
        kind = str(el.get("type") or "text").lower() if el.name == "input" else el.name
        if kind in IGNORED_INPUTS or el.has_attr("disabled"):
            continue
        fieldset = el.find_parent("fieldset")
        legend = fieldset.find("legend") if fieldset else None
        heading = el.find_previous(["h1", "h2", "h3", "h4", "legend"])
        gate = el.find_parent(attrs={"data-show-when": True})
        hidden_by = el.find_parent(
            lambda t: t.has_attr("hidden") or re.search(r"display\s*:\s*none", str(t.get("style", ""))) is not None
        )
        help_ids = str(el.get("aria-describedby") or "").split()
        raw.append(
            {
                "type": kind,
                "name": el.get("name"),
                "id": el.get("id"),
                "label": _html_label(soup, el),
                "group": legend.get_text(" ", strip=True) if legend else "",
                "section": heading.get_text(" ", strip=True) if heading else "",
                "required": el.has_attr("required") or el.get("aria-required") == "true",
                "value": el.get("value") if kind in ("radio", "checkbox") else (el.get("value") or ""),
                "checked": el.has_attr("checked"),
                "options": [
                    {"value": str(o.get("value", o.get_text(strip=True))), "label": o.get_text(" ", strip=True)}
                    for o in el.find_all("option")
                ],
                "pattern": el.get("pattern"),
                "min": el.get("min"),
                "max": el.get("max"),
                "minlength": el.get("minlength"),
                "maxlength": el.get("maxlength"),
                "accept": el.get("accept"),
                "placeholder": el.get("placeholder") or "",
                "readonly": el.has_attr("readonly"),
                "multiple": el.has_attr("multiple"),
                "help": " ".join(t.get_text(" ", strip=True) for i in help_ids if (t := soup.find(id=i))),
                "visible": hidden_by is None,
                "condition": gate.get("data-show-when") if gate else None,
            }
        )
    title = soup.find(["h1", "legend", "title"])
    form_name = title.get_text(" ", strip=True) if title else name
    return FormSchema(form_name=form_name, source=source, source_type="html", fields=fields_from_raw(raw))


# --- PDF -----------------------------------------------------------------------------------------

_WIDGETS = {
    pymupdf.PDF_WIDGET_TYPE_TEXT: FieldType.TEXT,
    pymupdf.PDF_WIDGET_TYPE_CHECKBOX: FieldType.CHECKBOX,
    pymupdf.PDF_WIDGET_TYPE_RADIOBUTTON: FieldType.RADIO,
    pymupdf.PDF_WIDGET_TYPE_COMBOBOX: FieldType.SELECT,
    pymupdf.PDF_WIDGET_TYPE_LISTBOX: FieldType.SELECT,
    pymupdf.PDF_WIDGET_TYPE_SIGNATURE: FieldType.SIGNATURE,
}


def _words(page: Any) -> list[Word]:
    return [Word(w[4], w[0], w[1], w[2], w[3], page=page.number + 1) for w in page.get_text("words")]


def _nearby_label(words: list[Word], rect: Any, *, right: bool = False) -> str:
    """Text beside a widget: to the right for tick boxes, otherwise to the left, otherwise just above."""
    middle = (rect.y0 + rect.y1) / 2
    row = [w for w in words if w.y0 - 2 <= middle <= w.y1 + 2]
    if rect.height > 24 and not any(w.x1 <= rect.x0 + 1 for w in row):
        # The label of a tall box usually sits level with its first line of text.
        row = [w for w in words if w.y1 > rect.y0 and w.y0 < rect.y0 + 18]
    if right:
        after = sorted((w for w in row if w.x0 >= rect.x1 - 1), key=lambda w: w.x0)
        taken: list[Word] = []
        for w in after:
            if taken and w.x0 - taken[-1].x1 > 14:
                break
            taken.append(w)
        if taken:
            return " ".join(w.text for w in taken)
    before = sorted((w for w in row if w.x1 <= rect.x0 + 1), key=lambda w: -w.x1)
    taken = []
    for w in before:
        if taken and taken[-1].x0 - w.x1 > 14:
            break
        taken.append(w)
    if taken:
        return " ".join(w.text for w in reversed(taken))
    above = [w for w in words if w.y1 <= rect.y0 + 2 and rect.y0 - w.y1 < 16 and w.x1 > rect.x0 - 2 and w.x0 < rect.x1]
    if above:
        lowest = max(w.y1 for w in above)
        return " ".join(w.text for w in sorted((w for w in above if lowest - w.y1 < 4), key=lambda w: w.x0))
    return ""


def _pdf_sections(page: Any) -> list[tuple[float, str]]:
    out = []
    for block in page.get_text("dict")["blocks"]:
        for line in block.get("lines", []):
            spans = [s for s in line["spans"] if s["text"].strip()]
            if spans and all(s["size"] >= 11.5 or "bold" in s["font"].lower() for s in spans):
                text = " ".join(s["text"].strip() for s in spans)
                if len(text) < 60 and not text.endswith(":") and "*" not in text:
                    out.append((line["bbox"][1], text))
    return out


def recognise_pdf(path: Path) -> FormSchema:
    fields: list[FormField] = []
    with pymupdf.open(path) as pdf:
        radio: dict[str, FormField] = {}
        for page in pdf:
            words, sections = _words(page), _pdf_sections(page)
            for w in page.widgets() or []:
                if w.field_type == pymupdf.PDF_WIDGET_TYPE_BUTTON:
                    continue
                kind = _WIDGETS.get(w.field_type, FieldType.TEXT)
                beside = _nearby_label(words, w.rect, right=kind in (FieldType.CHECKBOX, FieldType.RADIO))
                raw_label = w.field_label or beside or w.field_name
                label = clean_label(raw_label)
                required = bool(w.field_flags & 2) or bool(_REQUIRED_MARK.search(f"{raw_label} {beside}"))
                section = next((t for y, t in reversed(sections) if y < w.rect.y0), "")
                if kind == FieldType.RADIO:
                    state = _on_state(w)
                    if (existing := radio.get(w.field_name)) is not None:
                        existing.options.append(FieldOption(value=state, label=clean_label(beside) or state))
                        continue
                multiline = kind == FieldType.TEXT and bool(w.field_flags & 4096)
                kind = FieldType.MULTILINE if multiline else _infer(kind, label)
                script = w.script_format or ""
                fmt = re.search(r'AFDate_FormatEx?\("([^"]+)"', script)
                if fmt or (kind == FieldType.TEXT and _DATE_HINT.search(raw_label)):
                    kind = FieldType.DATE
                hint = _DATE_HINT.search(f"{raw_label} {beside}")
                field = FormField(
                    name=w.field_name,
                    label=label,
                    type=kind,
                    required=required,
                    options=[
                        FieldOption(value=c[0] if isinstance(c, tuple | list) else c,
                                    label=c[1] if isinstance(c, tuple | list) else c)
                        for c in (w.choice_values or [])
                        if (c[0] if isinstance(c, tuple | list) else c).strip()
                    ],
                    max_length=w.text_maxlen or None,
                    date_format=fmt[1] if fmt else hint.group() if hint else None,
                    section=section,
                    page=page.number + 1,
                    attestation=is_attestation(label, kind),
                    read_only=bool(w.field_flags & 1),
                    current_value=str(w.field_value) if w.field_value not in (None, "", "Off") else None,
                    locator={"kind": "widget", "name": w.field_name},
                )  # fmt: skip
                if kind == FieldType.RADIO:
                    field.options = [FieldOption(value=_on_state(w), label=clean_label(beside) or _on_state(w))]
                    group_words = [x for x in words if x.x1 < w.rect.x0 and abs(x.y0 - w.rect.y0) < 8]
                    prompt = " ".join(x.text for x in sorted(group_words, key=lambda x: x.x0))
                    field.label = clean_label(w.field_label or prompt or w.field_name)
                    radio[w.field_name] = field
                fields.append(field)
        pages = pdf.page_count
        if fields:
            name = (pdf.metadata or {}).get("title") or _pdf_title(pdf[0]) or path.stem
            return FormSchema(form_name=name, source=path.name, source_type="pdf", fields=fields, pages=pages)
        fields = _flat_pdf_fields(pdf)
        name = (pdf.metadata or {}).get("title") or _pdf_title(pdf[0]) or path.stem
    notes = ["this PDF has no interactive fields; blanks were located from the layout and text is drawn into them"]
    return FormSchema(form_name=name, source=path.name, source_type="pdf_flat", fields=fields, pages=pages, notes=notes)


def _on_state(widget: Any) -> str:
    try:
        return str(widget.on_state() or "Yes")
    except Exception:  # damaged appearance dictionaries; "Yes" is the PDF default
        return "Yes"


def _pdf_title(page: Any) -> str:
    spans = [
        (s["size"], s["text"].strip())
        for b in page.get_text("dict")["blocks"]
        for ln in b.get("lines", [])
        for s in ln["spans"]
        if s["text"].strip()
    ]
    return max(spans, key=lambda t: t[0])[1] if spans else ""


def _flat_pdf_fields(pdf: Any) -> list[FormField]:
    """Blanks in a printed form: runs of underscores or dots, ruled lines, and empty boxes."""
    fields: list[FormField] = []
    used: set[str] = set()
    for page in pdf:
        words = _words(page)
        blanks: list[pymupdf.Rect] = []
        for w in words:
            if m := re.search(r"_{4,}|\.{6,}", w.text):
                start = w.x0 + (w.x1 - w.x0) * m.start() / len(w.text)
                blanks.append(pymupdf.Rect(start, w.y0, w.x1, w.y1))
        for d in page.get_drawings():
            r = d["rect"]
            box = 60 < r.width < 480 and 10 < r.height < 90
            rule = 60 < r.width < 420 and r.height < 1.5
            if box or rule:
                area = pymupdf.Rect(r.x0, r.y0 - 14, r.x1, r.y1) if rule else r
                if not any(
                    area.x0 < (w.x0 + w.x1) / 2 < area.x1 and area.y0 < (w.y0 + w.y1) / 2 < area.y1 for w in words
                ):
                    blanks.append(area)
        merged: list[pymupdf.Rect] = []
        for r in sorted(blanks, key=lambda r: (round(r.y0), r.x0)):
            if merged and abs(merged[-1].y0 - r.y0) < 3 and r.x0 - merged[-1].x1 < 6:
                merged[-1] |= r
            else:
                merged.append(r)
        text_words = [w for w in words if not re.fullmatch(r"[_.]{4,}", w.text)]
        for r in merged:
            raw = _nearby_label(text_words, r)
            raw = re.sub(r"[_.]{4,}.*", "", raw)
            label = clean_label(raw)
            if not label:
                continue
            kind = _infer(FieldType.MULTILINE if r.height > 40 else FieldType.TEXT, label)
            name = base = _snake(label)
            n = 2
            while name in used:
                name, n = f"{base}_{n}", n + 1
            used.add(name)
            hint = _DATE_HINT.search(raw)
            fields.append(
                FormField(
                    name=name, label=label, type=kind, required=bool(_REQUIRED_MARK.search(raw)), page=page.number + 1,
                    date_format=hint.group() if hint else ("dd/mm/yyyy" if kind == FieldType.DATE else None),
                    attestation=is_attestation(label, kind),
                    locator={"kind": "rect", "page": page.number, "rect": [round(v, 2) for v in (r.x0, r.y0, r.x1, r.y1)]},
                )
            )  # fmt: skip
    return fields


# --- Excel ---------------------------------------------------------------------------------------


def recognise_xlsx(path: Path) -> FormSchema:
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter, range_boundaries

    wb = load_workbook(path)
    fields: list[FormField] = []
    title = ""
    for ws in wb.worksheets:
        lists: dict[str, list[str]] = {}
        rules: dict[str, Any] = {}
        for dv in ws.data_validations.dataValidation:
            choices: list[str] = []
            if dv.type == "list" and dv.formula1:
                if dv.formula1.startswith('"'):
                    choices = [c.strip() for c in dv.formula1.strip('"').split(",")]
                else:
                    ref = dv.formula1.lstrip("=").replace("$", "")
                    sheet, _, area = ref.rpartition("!")
                    target = wb[sheet.strip("'")] if sheet else ws
                    c1, r1, c2, r2 = range_boundaries(area)
                    choices = [
                        str(target.cell(r, c).value)
                        for r in range(r1 or 1, (r2 or 1) + 1)
                        for c in range(c1 or 1, (c2 or 1) + 1)
                        if target.cell(r, c).value is not None
                    ]
            for area in dv.sqref.ranges:
                for r in range(area.min_row, area.max_row + 1):
                    for c in range(area.min_col, area.max_col + 1):
                        ref = f"{get_column_letter(c)}{r}"
                        rules[ref] = dv
                        if choices:
                            lists[ref] = choices
        section = ""
        for row in ws.iter_rows():
            for cell in row:
                text = cell.value
                if not isinstance(text, str) or not text.strip() or text.startswith("="):
                    continue
                target = ws.cell(cell.row, cell.column + 1)
                bordered = bool(target.border and target.border.bottom and target.border.bottom.style)
                filled = bool(target.fill and target.fill.fill_type)
                looks_blank = target.value is None and (bordered or filled or target.coordinate in rules)
                if not looks_blank:
                    if cell.font and cell.font.b and ws.cell(cell.row, cell.column + 1).value is None:
                        section = clean_label(text)
                        title = title or section
                    continue
                label = clean_label(text)
                kind = FieldType.SELECT if target.coordinate in lists else _infer(FieldType.TEXT, label)
                dv = rules.get(target.coordinate)
                low = high = None
                if dv is not None and dv.type in ("whole", "decimal"):
                    kind = kind if kind in (FieldType.CURRENCY, FieldType.INTEGER) else (
                        FieldType.INTEGER if dv.type == "whole" else FieldType.NUMBER)  # fmt: skip
                    if dv.operator in (None, "between"):
                        low, high = dv.formula1, dv.formula2
                    elif dv.operator in ("greaterThan", "greaterThanOrEqual"):
                        low = dv.formula1
                    elif dv.operator in ("lessThan", "lessThanOrEqual"):
                        high = dv.formula1
                fields.append(
                    FormField(
                        name=_unique(_snake(label), fields),
                        label=label,
                        type=kind,
                        required=bool(_REQUIRED_MARK.search(text)),
                        options=[FieldOption(value=c, label=c) for c in lists.get(target.coordinate, [])],
                        minimum=low,
                        maximum=high,
                        section=section,
                        attestation=is_attestation(label, kind),
                        locator={"kind": "cell", "sheet": ws.title, "cell": target.coordinate},
                    )
                )
    return FormSchema(
        form_name=title or path.stem, source=path.name, source_type="xlsx", fields=fields, pages=len(wb.worksheets)
    )


def _unique(name: str, fields: list[FormField]) -> str:
    taken = {f.name for f in fields}
    n, candidate = 2, name
    while candidate in taken:
        candidate, n = f"{name}_{n}", n + 1
    return candidate


# --- Word ----------------------------------------------------------------------------------------

PLACEHOLDER = re.compile(r"\{\{\s*([\w .\-/]+?)\s*\}\}")
_BLANK = re.compile(r"(?P<label>[^_\n]{2,80}?)[:\s]*(?P<blank>_{4,}|\.{6,})")


def recognise_docx(path: Path) -> FormSchema:
    from docx import Document
    from docx.oxml.ns import qn
    from docx.table import Table

    d = Document(str(path))
    fields: list[FormField] = []
    title, section, table_index, para_index = "", "", -1, -1

    def add(raw: str, locator: dict[str, Any], options: list[str] | None = None) -> None:
        label = clean_label(raw)
        kind = FieldType.SELECT if options else _infer(FieldType.TEXT, label)
        hint = _DATE_HINT.search(raw)
        fields.append(
            FormField(
                name=_unique(_snake(label), fields), label=label, type=kind, required=bool(_REQUIRED_MARK.search(raw)),
                section=section, options=[FieldOption(value=o, label=o) for o in options or []],
                date_format=hint.group() if hint else ("dd/mm/yyyy" if kind == FieldType.DATE else None),
                attestation=is_attestation(label, kind), locator=locator,
            )
        )  # fmt: skip

    for block in d.iter_inner_content():
        if isinstance(block, Table):
            table_index += 1
            for r, row in enumerate(block.rows):
                cells = row.cells
                for c in range(len(cells) - 1):
                    here, nxt = cells[c].text.strip(), cells[c + 1].text.strip()
                    if here and not nxt and not cells[c + 1]._tc.findall(".//" + qn("w:sdt")):
                        add(here, {"kind": "table_cell", "table": table_index, "row": r, "col": c + 1})
            continue
        para_index += 1
        text = block.text
        style = (block.style.name if block.style else "") or ""
        if style.startswith(("Title", "Heading")) and text.strip():
            title = title or text.strip()
            section = text.strip()
            continue
        for m in _BLANK.finditer(text):
            add(m["label"], {"kind": "blank", "paragraph": para_index, "blank": m["blank"]})
    seen = set()
    body_text = "\n".join(t.text or "" for t in d.element.body.iter(qn("w:t")))
    joined = "\n".join(p.text for p in d.paragraphs) + "\n" + body_text
    for m in PLACEHOLDER.finditer(joined):
        if m[1] not in seen:
            seen.add(m[1])
            add(m[1].replace("_", " "), {"kind": "placeholder", "token": m[1]})
    for sdt in d.element.body.iter(qn("w:sdt")):
        props = sdt.find(qn("w:sdtPr"))
        alias = props.find(qn("w:alias")) if props is not None else None
        tag = props.find(qn("w:tag")) if props is not None else None
        name = alias if alias is not None else tag
        if name is None:
            continue
        ident = (tag if tag is not None else name).get(qn("w:val"))
        options = [i.get(qn("w:value")) or i.get(qn("w:displayText")) for i in props.iter(qn("w:listItem"))]
        add(name.get(qn("w:val")) or ident, {"kind": "sdt", "tag": ident}, [o for o in options if o])
    return FormSchema(form_name=title or path.stem, source=path.name, source_type="docx", fields=fields)


def recognise_file(path: Path) -> FormSchema:
    suffix = path.suffix.lower()
    if suffix == ".pdf":
        schema = recognise_pdf(path)
    elif suffix in (".xlsx", ".xlsm"):
        schema = recognise_xlsx(path)
    elif suffix == ".docx":
        schema = recognise_docx(path)
    elif suffix in (".html", ".htm"):
        schema = recognise_html(path.read_text(encoding="utf-8", errors="replace"), name=path.stem, source=path.name)
    else:
        raise ValidationFailed(f"'{suffix}' is not a supported form type (PDF, XLSX, DOCX or HTML)")
    if not schema.fields:
        raise ValidationFailed(f"no form fields were found in {path.name}")
    return schema
