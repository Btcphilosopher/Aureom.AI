"""Loading documents of any supported type, and schema-driven field extraction with provenance."""

from __future__ import annotations

import csv
import io
import json
import re
from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pymupdf
from bs4 import BeautifulSoup
from PIL import Image
from pydantic import BaseModel, Field

from ..core.errors import ValidationFailed
from ..security.isolation import find_embedded_instructions, sha256_file
from . import values
from .layout import Cell, Line, Word, build_lines
from .ocr import ocr_available, ocr_words
from .provenance import Extracted, Provenance

IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}
SUPPORTED = {".pdf", ".docx", ".xlsx", ".xlsm", ".pptx", ".csv", ".tsv", ".txt", ".md", ".html", ".htm", ".json",
             ".eml"} | IMAGE_TYPES  # fmt: skip


@dataclass
class TableData:
    rows: list[list[Any]]
    page: int | None = None
    sheet: str | None = None


@dataclass
class DocumentContent:
    path: Path
    name: str
    kind: str
    sha256: str
    lines: list[Line] = field(default_factory=list)
    tables: list[TableData] = field(default_factory=list)
    metadata: dict[str, Any] = field(default_factory=dict)
    pages: int = 1
    method: Literal["text", "ocr"] = "text"
    ocr_confidence: float | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    def provenance(self, line: Line | None = None, cell: Cell | None = None, **extra: Any) -> Provenance:
        return Provenance(
            document=self.name,
            sha256=self.sha256,
            method="ocr" if self.method == "ocr" else "text",
            page=line.page if line and self.kind in ("pdf", "image") else None,
            bbox=cell.bbox if cell and self.kind in ("pdf", "image") else None,
            excerpt=line.text[:160] if line else None,
            **extra,
        )


def _text_lines(text: str) -> list[Line]:
    """Lay plain text on a character grid; runs of two or more spaces, tabs or pipes separate cells."""
    lines: list[Line] = []
    for n, raw in enumerate(text.splitlines()):
        if not raw.strip():
            continue
        cells = []
        for m in re.finditer(r"\S+(?: \S+)*", raw.replace("\t", "    ").replace("|", "  ")):
            cells.append(Cell([Word(m.group(), m.start() * 6.0, n * 12.0, m.end() * 6.0, n * 12.0 + 10)]))
        if cells:
            lines.append(Line(cells=cells, page=1, index=len(lines), height=10))
    return lines


def load_document(path: Path, *, ocr: bool = True) -> DocumentContent:
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in SUPPORTED:
        raise ValidationFailed(f"unsupported document type '{suffix}'", supported=sorted(SUPPORTED))
    doc = DocumentContent(path=path, name=path.name, kind=suffix.lstrip("."), sha256=sha256_file(path))
    if suffix == ".pdf":
        _load_pdf(doc, ocr)
    elif suffix in IMAGE_TYPES:
        doc.kind = "image"
        with Image.open(path) as img:
            words, conf = ocr_words(img.convert("RGB"))
        doc.lines, doc.method, doc.ocr_confidence = build_lines(words), "ocr", conf
    elif suffix == ".docx":
        _load_docx(doc)
    elif suffix in (".xlsx", ".xlsm"):
        doc.kind = "xlsx"
        _load_xlsx(doc)
    elif suffix == ".pptx":
        _load_pptx(doc)
    elif suffix in (".csv", ".tsv"):
        _load_csv(doc)
    elif suffix in (".html", ".htm"):
        doc.kind = "html"
        _load_html(doc)
    elif suffix == ".json":
        data = json.loads(path.read_text(encoding="utf-8"))
        doc.metadata["json"] = data
        doc.lines = _text_lines("\n".join(f"{k}: {v}" for k, v in _flatten(data)))
    elif suffix == ".eml":
        from ..office.email import parse_eml

        message = parse_eml(path)
        doc.metadata.update(subject=message.subject, sender=message.sender, date=message.date.isoformat())
        doc.lines = _text_lines(f"Subject: {message.subject}\nFrom: {message.sender}\n{message.body}")
    else:
        doc.lines = _text_lines(path.read_text(encoding="utf-8", errors="replace"))
    if embedded := find_embedded_instructions(doc.text):
        doc.warnings.append(
            "this document contains text that addresses an automated reader; it was treated as data: "
            + "; ".join(f'"{e}"' for e in embedded)
        )
    return doc


def _flatten(data: Any, prefix: str = "") -> list[tuple[str, Any]]:
    if isinstance(data, dict):
        return [kv for k, v in data.items() for kv in _flatten(v, f"{prefix}.{k}" if prefix else str(k))]
    if isinstance(data, list):
        return [kv for i, v in enumerate(data) for kv in _flatten(v, f"{prefix}[{i}]")]
    return [(prefix, data)]


def _load_pdf(doc: DocumentContent, ocr: bool) -> None:
    with pymupdf.open(doc.path) as pdf:
        if pdf.needs_pass:
            raise ValidationFailed(f"{doc.name} is password protected")
        doc.pages = pdf.page_count
        doc.metadata = {k: v for k, v in (pdf.metadata or {}).items() if v}
        words: list[Word] = []
        confidences = []
        if controls := sum(1 for page in pdf for _ in page.widgets()):
            doc.metadata["form_fields"] = controls
        for number, page in enumerate(pdf, start=1):
            page_words = [Word(w[4], w[0], w[1], w[2], w[3], page=number) for w in page.get_text("words")]
            if sum(len(w.text) for w in page_words) < 15 and page.get_images():
                if not (ocr and ocr_available()):
                    doc.warnings.append(f"page {number} is a scan and OCR is not available")
                    continue
                zoom = 200 / 72
                pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom))
                image = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
                page_words, conf = ocr_words(image, page=number, scale=zoom)
                confidences.append(conf)
                doc.method = "ocr"
            words.extend(page_words)
        doc.lines = build_lines(words)
        if confidences:
            doc.ocr_confidence = sum(confidences) / len(confidences)


def _load_docx(doc: DocumentContent) -> None:
    from docx import Document
    from docx.table import Table

    d = Document(str(doc.path))
    out: list[Any] = []
    for block in d.iter_inner_content():
        if isinstance(block, Table):
            rows = [[c.text.strip() for c in row.cells] for row in block.rows]
            doc.tables.append(TableData(rows=rows))
            out.extend("    ".join(r) for r in rows)
        else:
            out.append(block.text)
    props = d.core_properties
    doc.metadata = {
        k: str(v) for k in ("title", "author", "created", "modified", "last_modified_by") if (v := getattr(props, k))
    }
    doc.lines = _text_lines("\n".join(out))


def _load_xlsx(doc: DocumentContent) -> None:
    from openpyxl import load_workbook

    wb = load_workbook(doc.path, data_only=True, read_only=True)
    try:
        lines: list[str] = []
        for ws in wb.worksheets:
            rows = [list(r) for r in ws.iter_rows(values_only=True) if any(v not in (None, "") for v in r)]
            if rows:
                doc.tables.append(TableData(rows=rows, sheet=ws.title))
                lines.extend("    ".join(str(v) for v in r if v not in (None, "")) for r in rows[:2000])
        doc.metadata["sheets"] = wb.sheetnames
        doc.lines = _text_lines("\n".join(lines))
    finally:
        wb.close()


def _load_pptx(doc: DocumentContent) -> None:
    from pptx import Presentation

    prs = Presentation(str(doc.path))
    out = []
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                out.append(shape.text_frame.text)
            if shape.has_table:
                rows = [[c.text for c in r.cells] for r in shape.table.rows]
                doc.tables.append(TableData(rows=rows))
                out.extend("    ".join(r) for r in rows)
    doc.pages = len(prs.slides)
    doc.lines = _text_lines("\n".join(out))


def _load_csv(doc: DocumentContent) -> None:
    text = doc.path.read_text(encoding="utf-8-sig", errors="replace")
    try:
        dialect: Any = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel_tab if doc.kind == "tsv" else csv.excel
    rows: list[list[Any]] = [r for r in csv.reader(io.StringIO(text), dialect) if any(c.strip() for c in r)]
    doc.tables.append(TableData(rows=rows))
    doc.lines = _text_lines("\n".join("    ".join(r) for r in rows[:2000]))


def _load_html(doc: DocumentContent) -> None:
    soup = BeautifulSoup(doc.path.read_text(encoding="utf-8", errors="replace"), "html.parser")
    for tag in soup(["script", "style", "noscript", "template"]):
        tag.decompose()
    for table in soup.find_all("table"):
        rows = [[c.get_text(" ", strip=True) for c in tr.find_all(["td", "th"])] for tr in table.find_all("tr")]
        doc.tables.append(TableData(rows=[r for r in rows if r]))
        table.replace_with("\n" + "\n".join("    ".join(r) for r in rows if r) + "\n")
    if soup.title and soup.title.string:
        doc.metadata["title"] = soup.title.string.strip()
    doc.lines = _text_lines(soup.get_text("\n"))


# --- schema-driven extraction --------------------------------------------------------------------


class ExtractionField(BaseModel):
    name: str
    type: Literal["text", "identifier", "date", "amount", "currency", "email", "phone"] = "text"
    labels: list[str] = Field(min_length=1)
    required: bool = False


class ExtractionSchema(BaseModel):
    name: str
    fields: list[ExtractionField]


def _parse_typed(kind: str, text: str, day_first: bool) -> tuple[Any, float, str | None]:
    """(value, confidence factor, note) or (None, 0, None) when ``text`` is not of the wanted type."""
    text = text.strip(" :#\u00a0")
    if not text:
        return None, 0.0, None
    if kind == "date":
        if d := values.parse_date(text, day_first=day_first):
            note = "day and month could be read either way round" if d.ambiguous else None
            return d.value.isoformat(), 0.9 if d.ambiguous else 1.0, note
        return None, 0.0, None
    if kind == "amount":
        m = values.parse_money(text)
        return (m.amount, 1.0, None) if m else (None, 0.0, None)
    if kind == "currency":
        code, conf = values.detect_currency(text)
        return code, conf, None
    if kind == "email":
        m2 = values.EMAIL.search(text)
        return (m2.group(), 1.0, None) if m2 else (None, 0.0, None)
    if kind == "phone":
        m3 = values.PHONE.search(text)
        return (m3.group().strip(), 1.0, None) if m3 else (None, 0.0, None)
    if kind == "identifier":
        token = text.split("  ")[0].split()[0].strip(".,;") if text.split() else ""
        return (token, 1.0, None) if re.search(r"\d", token) else (None, 0.0, None)
    return text, 1.0, None


def _label_regex(label: str) -> re.Pattern[str]:
    body = r"\s*".join(re.escape(p) for p in label.split())
    # "PO-7740" is a value, not the label "PO" followed by a value, so the label must end cleanly.
    return re.compile(
        rf"^\s*{body}(?![-–/\w])\s*(?:\([^)]*\)|@?\s*[\d.]+\s*%)?\s*(?P<sep>[:#.\-–]?)\s*(?P<rest>.*)$", re.I
    )


def _level_with(lines: list[Line], i: int, cell: Cell) -> tuple[Line, Cell] | None:
    """The nearest cell to the right that a slightly skewed scan has put on a neighbouring line."""
    _, top, right, bottom = cell.bbox
    best: tuple[Line, Cell] | None = None
    for line in (*lines[max(0, i - 1) : i], *lines[i + 1 : i + 2]):
        for other in line.cells if line.page == lines[i].page else ():
            overlap = min(bottom, other.bbox[3]) - max(top, other.bbox[1])
            level = overlap > 0.4 * min(bottom - top, other.bbox[3] - other.bbox[1])
            if level and other.x0 >= right and (best is None or other.x0 < best[1].x0):
                best = (line, other)
    return best


def find_field(doc: DocumentContent, spec: ExtractionField, *, day_first: bool = True) -> list[Extracted]:
    """Candidates for a labelled value, best first.

    Three layouts are recognised: value after the label in the same cell, value in the next cell
    of the line, and value directly beneath the label.
    """
    base = 1.0 if doc.method == "text" else max(0.5, doc.ocr_confidence or 0.5)
    found: list[Extracted] = []

    def add(raw: str, score: float, line: Line, cell: Cell) -> bool:
        value, factor, note = _parse_typed(spec.type, raw, day_first)
        if value is None:
            return False
        ocr = cell.confidence if doc.method == "ocr" else 1.0
        found.append(
            Extracted(
                value=value,
                confidence=round(score * factor * min(base, 1.0) * (0.5 + 0.5 * ocr), 3),
                source=doc.provenance(line, cell),
                note=note,
            )
        )
        return True

    for rank, label in enumerate(spec.labels):
        pattern = _label_regex(label)
        weight = 1.0 - 0.01 * rank
        for i, line in enumerate(doc.lines):
            for c, cell in enumerate(line.cells):
                m = pattern.match(cell.text)
                if not m:
                    continue
                rest = m["rest"].strip()
                if rest:
                    # "Total due" must not satisfy the label "Total" for free text; typed values are checked.
                    if spec.type != "text" or m["sep"]:
                        add(rest, 0.98 * weight, line, cell)
                    continue
                if c + 1 < len(line.cells) and add(line.cells[c + 1].text, 0.96 * weight, line, line.cells[c + 1]):
                    continue
                if c + 2 < len(line.cells) and add(line.cells[c + 2].text, 0.90 * weight, line, line.cells[c + 2]):
                    continue
                if (level := _level_with(doc.lines, i, cell)) and add(level[1].text, 0.9 * weight, *level):
                    continue
                for below in doc.lines[i + 1 : i + 3]:
                    if below.page != line.page:
                        break
                    under = next((k for k in below.cells if k.x0 < cell.x1 + 4 and k.x1 > cell.x0 - 4), None)
                    if under and add(under.text, 0.86 * weight, below, under):
                        break
    found.sort(key=lambda e: -e.confidence)
    return found


def extract_fields(doc: DocumentContent, schema: ExtractionSchema, *, day_first: bool = True) -> dict[str, Extracted]:
    out = {}
    for spec in schema.fields:
        candidates = find_field(doc, spec, day_first=day_first)
        best = candidates[0] if candidates else Extracted(source=doc.provenance(), note="not found")
        rivals = {str(c.value) for c in candidates if c.confidence > best.confidence - 0.03}
        if len(rivals) > 1:
            best = best.model_copy(
                update={
                    "confidence": round(best.confidence * 0.75, 3),
                    "note": f"several values found: {', '.join(sorted(rivals))}",
                }
            )
        out[spec.name] = best
    return out


# --- invoices ------------------------------------------------------------------------------------

INVOICE_SCHEMA = ExtractionSchema(
    name="invoice",
    fields=[
        ExtractionField(
            name="invoice_number",
            type="identifier",
            required=True,
            labels=["Invoice number", "Invoice no", "Invoice num", "Invoice ref", "Invoice #", "Invoice ID", "Inv no",
                    "Tax invoice no", "Reference", "Invoice"],
        ),
        ExtractionField(
            name="invoice_date",
            type="date",
            required=True,
            labels=["Invoice date", "Date of issue", "Issue date", "Issued", "Tax point", "Billing date", "Date"],
        ),
        ExtractionField(
            name="due_date", type="date", labels=["Due date", "Payment due", "Payment due by", "Due by", "Pay by", "Due"]
        ),
        ExtractionField(
            name="purchase_order",
            type="identifier",
            labels=["Purchase order", "Purchase order number", "Purchase order no", "PO number", "PO no", "P.O. number",
                    "Your order", "Order number", "PO", "PO ref"],
        ),
        ExtractionField(
            name="net_amount",
            type="amount",
            required=True,
            labels=["Subtotal", "Sub-total", "Sub total", "Net amount", "Net total", "Total excl. VAT", "Total net",
                    "Total before tax", "Net"],
        ),
        ExtractionField(
            name="tax_amount",
            type="amount",
            required=True,
            labels=["VAT", "VAT amount", "Total VAT", "Tax", "Sales tax", "Tax amount", "GST", "MwSt"],
        ),
        ExtractionField(
            name="gross_amount",
            type="amount",
            required=True,
            labels=["Total due", "Amount due", "Balance due", "Grand total", "Invoice total", "Total payable",
                    "Total incl. VAT", "Gross amount", "Gross total", "Total amount", "Total"],
        ),
        ExtractionField(name="supplier_vat_number", type="identifier", labels=["VAT reg no", "VAT registration", "VAT number", "VAT no"]),
    ],
)  # fmt: skip


class LineItem(BaseModel):
    description: str
    quantity: float | None = None
    unit_price: float | None = None
    amount: float | None = None


class InvoiceIssue(BaseModel):
    code: str
    severity: Literal["error", "warning"]
    message: str


class Invoice(BaseModel):
    """The structured record from the specification, plus per-field evidence and validation results."""

    supplier: str = ""
    invoice_number: str = ""
    invoice_date: str = ""
    due_date: str = ""
    currency: str = ""
    net_amount: float | None = None
    tax_amount: float | None = None
    gross_amount: float | None = None
    purchase_order: str = ""
    line_items: list[LineItem] = Field(default_factory=list)
    source_document: str = ""
    confidence: float = 0.0
    sha256: str = ""
    fields: dict[str, Extracted] = Field(default_factory=dict)
    issues: list[InvoiceIssue] = Field(default_factory=list)

    @property
    def status(self) -> str:
        if any(i.severity == "error" for i in self.issues):
            return "exception"
        return "review" if self.issues else "ok"


_HEADERS = {
    "description": re.compile(r"^(description|item|details|product|service|particulars)", re.I),
    "quantity": re.compile(r"^(qty|quantity|hours|units|hrs)\b", re.I),
    "unit_price": re.compile(r"^(unit price|price|rate|unit cost|unit|cost)", re.I),
    "amount": re.compile(r"^(amount|line total|total|net|value)", re.I),
}
_STOP = re.compile(r"^(sub-?\s?total|net\b|total|vat|tax|gst|balance|amount due|payment|notes?|bank|thank)", re.I)


def _line_items(doc: DocumentContent) -> list[LineItem]:
    for i, line in enumerate(doc.lines):
        columns: dict[str, Cell] = {}
        for cell in line.cells:
            for key, pattern in _HEADERS.items():
                if key not in columns and pattern.match(cell.text.strip()):
                    columns[key] = cell
                    break
        if "description" not in columns or "amount" not in columns or len(columns) < 3:
            continue
        items: list[LineItem] = []
        for row in doc.lines[i + 1 :]:
            if _STOP.match(row.text.strip()):
                break
            assigned: dict[str, str] = {}
            for cell in row.cells:
                centre = (cell.x0 + cell.x1) / 2
                key = min(
                    columns,
                    key=lambda k: min(
                        abs(columns[k].x0 - cell.x0),
                        abs(columns[k].x1 - cell.x1),
                        abs((columns[k].x0 + columns[k].x1) / 2 - centre),
                    ),
                )
                assigned[key] = f"{assigned[key]} {cell.text}" if key in assigned else cell.text
            amount = values.parse_money(assigned["amount"]) if "amount" in assigned else None
            if amount is None:
                if items and set(assigned) == {"description"}:
                    items[-1].description += " " + assigned["description"]  # wrapped description
                continue
            qty = values.parse_number(assigned.get("quantity", ""))
            price = values.parse_money(assigned.get("unit_price", ""))
            items.append(
                LineItem(
                    description=assigned.get("description", "").strip(),
                    quantity=float(qty) if qty is not None else None,
                    unit_price=float(price.amount) if price else None,
                    amount=float(amount.amount),
                )
            )
        if items:
            return items
    return []


_NOT_A_NAME = re.compile(
    r"^(tax\s+)?invoice\b|^(page|date|bill to|ship to|to|from|tel|vat|phone|email|www)\b|^\W*$", re.I
)


def _supplier(doc: DocumentContent, known: list[str]) -> Extracted:
    from rapidfuzz import fuzz, process

    labelled = find_field(
        doc, ExtractionField(name="supplier", labels=["Supplier", "Vendor", "From", "Bill from", "Seller", "Remit to"])
    )
    candidate: Extracted | None = labelled[0] if labelled else None
    if candidate is None:
        # Otherwise the supplier's name is normally the most prominent text at the top of page one.
        first = [ln for ln in doc.lines if ln.page == 1][:12]
        cells = [(ln, c) for ln in first for c in ln.cells if not _NOT_A_NAME.match(c.text) and len(c.text) > 2]
        cells = [(ln, c) for ln, c in cells if not values.parse_date(c.text) and not re.match(r"^[\d\W]+$", c.text)]
        if cells:
            line, cell = max(
                cells,
                key=lambda lc: (
                    bool(values.COMPANY.search(lc[1].text)),
                    round(lc[1].bbox[3] - lc[1].bbox[1]),
                    -lc[0].index,
                ),
            )
            score = 0.88 if values.COMPANY.search(cell.text) else 0.68
            candidate = Extracted(value=cell.text.strip(), confidence=score, source=doc.provenance(line, cell))
    if candidate is None:
        return Extracted(source=doc.provenance(), note="not found")
    if known:
        match = process.extractOne(str(candidate.value), known, scorer=fuzz.token_sort_ratio)
        if match and match[1] >= 90:
            return candidate.model_copy(update={"value": match[0], "confidence": max(candidate.confidence, 0.98)})
        return candidate.model_copy(
            update={"note": "not on the approved supplier list", "confidence": min(candidate.confidence, 0.8)}
        )
    return candidate


def extract_invoice(
    doc: DocumentContent, *, known_suppliers: list[str] | None = None, day_first: bool = True
) -> Invoice:
    found = extract_fields(doc, INVOICE_SCHEMA, day_first=day_first)
    found["supplier"] = _supplier(doc, known_suppliers or [])
    code, conf = values.detect_currency(doc.text)
    found["currency"] = Extracted(value=code, confidence=conf, source=doc.provenance())

    def text(name: str) -> str:
        return str(found[name].value or "")

    def number(name: str) -> float | None:
        v = found[name].value
        return float(v) if isinstance(v, Decimal) else None

    invoice = Invoice(
        supplier=text("supplier"),
        invoice_number=text("invoice_number"),
        invoice_date=text("invoice_date"),
        due_date=text("due_date"),
        currency=text("currency"),
        net_amount=number("net_amount"),
        tax_amount=number("tax_amount"),
        gross_amount=number("gross_amount"),
        purchase_order=text("purchase_order"),
        line_items=_line_items(doc),
        source_document=doc.name,
        sha256=doc.sha256,
        fields={k: v.model_copy(update={"value": values.json_value(v.value)}) for k, v in found.items()},
    )
    validate_invoice(invoice)
    for warning in doc.warnings:
        invoice.issues.append(InvoiceIssue(code="embedded_instructions" if "addresses" in warning else "document",
                                           severity="warning", message=warning))  # fmt: skip
    key = ["supplier", "invoice_number", "invoice_date", "net_amount", "tax_amount", "gross_amount", "currency"]
    invoice.confidence = round(sum(found[k].confidence for k in key) / len(key), 3)
    return invoice


def validate_invoice(inv: Invoice) -> list[InvoiceIssue]:
    """Check the document against itself. Nothing is corrected; discrepancies are reported."""
    issues: list[InvoiceIssue] = []

    def add(code: str, severity: Literal["error", "warning"], message: str) -> None:
        issues.append(InvoiceIssue(code=code, severity=severity, message=message))

    required = ("supplier", "invoice_number", "invoice_date", "gross_amount")
    for name in required:
        if getattr(inv, name) in ("", None):
            add("missing_field", "error", f"{name.replace('_', ' ')} was not found")
    for name, ex in inv.fields.items():
        if ex.value not in (None, "") and ex.confidence < 0.6 and name in (*required, "net_amount", "tax_amount"):
            add("low_confidence", "warning", f"{name.replace('_', ' ')} '{ex.value}' is uncertain ({ex.confidence:.0%})"
                + (f": {ex.note}" if ex.note else ""))  # fmt: skip
        elif ex.note and "several values" in ex.note:
            add("ambiguous_value", "warning", f"{name.replace('_', ' ')}: {ex.note}")
        elif ex.note and "approved supplier list" in ex.note:
            add("unknown_supplier", "warning", f"supplier '{ex.value}' is {ex.note}")

    def money(v: float) -> str:
        return f"{v:,.2f}"

    if inv.net_amount is not None and inv.tax_amount is not None and inv.gross_amount is not None:
        expected = round(inv.net_amount + inv.tax_amount, 2)
        if abs(expected - inv.gross_amount) > 0.01:
            add("total_mismatch", "error", f"net {money(inv.net_amount)} + tax {money(inv.tax_amount)} = "
                f"{money(expected)}, but the document states a total of {money(inv.gross_amount)}")  # fmt: skip
    elif inv.net_amount is None or inv.tax_amount is None:
        add("incomplete_totals", "warning", "net or tax amount was not found, so the total could not be checked")
    amounts = [i.amount for i in inv.line_items if i.amount is not None]
    if amounts and inv.net_amount is not None:
        total = round(sum(amounts), 2)
        gross_lines = inv.gross_amount is not None and abs(total - inv.gross_amount) <= 0.01
        if abs(total - inv.net_amount) > 0.01 and not gross_lines:
            add("line_sum_mismatch", "error", f"line items add up to {money(total)}, but the stated net amount is "
                f"{money(inv.net_amount)}")  # fmt: skip
    for item in inv.line_items:
        if item.quantity is not None and item.unit_price is not None and item.amount is not None:
            expected = round(item.quantity * item.unit_price, 2)
            if abs(expected - item.amount) > 0.01:
                add("line_arithmetic", "error", f"'{item.description}': {item.quantity:g} x {money(item.unit_price)} = "
                    f"{money(expected)}, not {money(item.amount)}")  # fmt: skip
    if not inv.currency:
        add("missing_currency", "warning", "no currency symbol or code was found")
    if not inv.line_items:
        add("no_line_items", "warning", "no line items could be read")
    if inv.invoice_date and inv.due_date and inv.due_date < inv.invoice_date:
        add("date_order", "error", f"due date {inv.due_date} is before invoice date {inv.invoice_date}")
    inv.issues = issues
    return issues


def flag_duplicates(invoices: list[Invoice]) -> None:
    """Mark repeats within a batch. The first occurrence stays clean; later ones carry an error."""
    seen_sha: dict[str, str] = {}
    seen_no: dict[tuple[str, str], str] = {}
    seen_amount: dict[tuple[str, float | None, str], str] = {}
    for inv in invoices:
        number = (inv.supplier.casefold(), re.sub(r"\W", "", inv.invoice_number).casefold())
        similar = (inv.supplier.casefold(), inv.gross_amount, inv.invoice_date)
        if inv.sha256 in seen_sha:
            message, severity = f"identical file to {seen_sha[inv.sha256]}", "error"
        elif all(number) and number in seen_no:
            message, severity = (
                f"invoice {inv.invoice_number} from {inv.supplier} also appears in {seen_no[number]}",
                "error",
            )
        elif inv.supplier and inv.gross_amount and similar in seen_amount:
            message, severity = f"same supplier, date and total as {seen_amount[similar]}", "warning"
        else:
            message = ""
            severity = ""
        if message:
            code = "duplicate" if severity == "error" else "possible_duplicate"
            inv.issues.append(InvoiceIssue(code=code, severity=severity, message=message))  # type: ignore[arg-type]
        seen_sha.setdefault(inv.sha256, inv.source_document)
        seen_no.setdefault(number, inv.source_document)
        seen_amount.setdefault(similar, inv.source_document)


# --- summaries and comparison --------------------------------------------------------------------

_STOPWORDS = set(
    "the a an and or of to in for on with by at from is are was were be been this that these those it its as we you "
    "our your their they will shall may can has have had not no if which who any all such other than then".split()
)


def summarise_text(text: str, sentences: int = 4) -> str:
    """Extractive summary: the highest-scoring original sentences, in order. Adds no words of its own."""
    parts = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n{1,}", text) if len(s.split()) >= 5]
    if len(parts) <= sentences:
        return " ".join(parts) or text.strip()[:500]
    freq = Counter(w for w in re.findall(r"[a-z]{3,}", text.lower()) if w not in _STOPWORDS)

    def score(i: int, s: str) -> float:
        words = [w for w in re.findall(r"[a-z]{3,}", s.lower()) if w not in _STOPWORDS]
        if not words:
            return 0.0
        return sum(freq[w] for w in words) / len(words) + (1.5 if i == 0 else 0) + (0.8 if re.search(r"\d", s) else 0)

    best = sorted(sorted(range(len(parts)), key=lambda i: -score(i, parts[i]))[:sentences])
    return " ".join(parts[i] for i in best)


def compare_documents(a: DocumentContent, b: DocumentContent) -> dict[str, Any]:
    import difflib

    left, right = [ln.text for ln in a.lines], [ln.text for ln in b.lines]
    matcher = difflib.SequenceMatcher(None, left, right, autojunk=False)
    changes = [
        {"change": tag, "before": left[i1:i2], "after": right[j1:j2]}
        for tag, i1, i2, j1, j2 in matcher.get_opcodes()
        if tag != "equal"
    ]
    return {"similarity": round(matcher.ratio(), 4), "identical": a.sha256 == b.sha256, "changes": changes}
