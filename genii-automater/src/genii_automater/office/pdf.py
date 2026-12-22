"""PDF automation: text and tables, splitting, merging, rearranging, comparison and generation."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pymupdf
from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import cm
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.platypus import Image, PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ..core.errors import ValidationFailed
from .report import Report, cell_text, is_numeric

_INK, _MUTED = colors.HexColor("#191919"), colors.HexColor("#5a6470")


def _new(path: Path) -> Path:
    if path.exists():
        raise ValidationFailed(f"{path.name} already exists; outputs never overwrite existing files")
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


def extract_tables(path: Path) -> list[dict[str, Any]]:
    """Ruled tables as rows of text."""
    out = []
    with pymupdf.open(path) as pdf:
        for page in pdf:
            for t in page.find_tables().tables:
                rows = [[(c or "").strip() for c in row] for row in t.extract()]
                out.append({"page": page.number + 1, "rows": rows, "bbox": [round(v, 1) for v in t.bbox]})
    return out


def merge(paths: list[Path], target: Path) -> Path:
    if not paths:
        raise ValidationFailed("nothing to merge")
    with pymupdf.open() as out:
        for p in paths:
            with pymupdf.open(p) as src:
                out.insert_pdf(src)
        expected = out.page_count
        out.save(_new(target), garbage=3, deflate=True)
    with pymupdf.open(target) as check:
        if check.page_count != expected:
            raise ValidationFailed("the merged file does not have the expected number of pages")
    return target


def split(path: Path, outdir: Path, ranges: list[tuple[int, int]] | None = None) -> list[Path]:
    """Split into one file per page, or per inclusive 1-based range."""
    out = []
    with pymupdf.open(path) as src:
        for start, end in ranges or [(n, n) for n in range(1, src.page_count + 1)]:
            if not 1 <= start <= end <= src.page_count:
                raise ValidationFailed(f"pages {start}-{end} are not in a {src.page_count}-page document")
            label = f"p{start}" if start == end else f"p{start}-{end}"
            with pymupdf.open() as part:
                part.insert_pdf(src, from_page=start - 1, to_page=end - 1)
                target = _new(outdir / f"{path.stem} {label}.pdf")
                part.save(target, garbage=3, deflate=True)
            out.append(target)
    return out


def rearrange(path: Path, target: Path, order: list[int], rotate: dict[int, int] | None = None) -> Path:
    """Keep the listed 1-based pages in the given order; pages left out are dropped."""
    with pymupdf.open(path) as pdf:
        if not order or any(not 1 <= n <= pdf.page_count for n in order):
            raise ValidationFailed(f"page numbers must be between 1 and {pdf.page_count}")
        for page, angle in (rotate or {}).items():
            pdf[page - 1].set_rotation(angle)
        pdf.select([n - 1 for n in order])
        pdf.save(_new(target), garbage=3, deflate=True)
    return target


def compare_pdf(a: Path, b: Path) -> dict[str, Any]:
    from ..documents.extraction import compare_documents, load_document

    left, right = load_document(a), load_document(b)
    return {**compare_documents(left, right), "pages": [left.pages, right.pages]}


def render_page(path: Path, target: Path, page: int = 1, dpi: int = 110) -> Path:
    with pymupdf.open(path) as pdf:
        pdf[page - 1].get_pixmap(dpi=dpi).save(target)
    return target


def _styles() -> dict[str, ParagraphStyle]:
    body = ParagraphStyle("body", fontName="Helvetica", fontSize=9.8, leading=14, textColor=_INK, spaceAfter=7)
    return {
        "title": ParagraphStyle("title", parent=body, fontName="Helvetica-Bold", fontSize=20, leading=24, spaceAfter=4),
        "subtitle": ParagraphStyle("subtitle", parent=body, fontSize=10.5, textColor=_MUTED, spaceAfter=12),
        "h1": ParagraphStyle("h1", parent=body, fontName="Helvetica-Bold", fontSize=14, leading=18, spaceBefore=12, spaceAfter=5, keepWithNext=1),
        "h2": ParagraphStyle("h2", parent=body, fontName="Helvetica-Bold", fontSize=11.5, leading=15, spaceBefore=9, spaceAfter=4, keepWithNext=1),
        "body": body,
        "bullet": ParagraphStyle("bullet", parent=body, leftIndent=13, bulletIndent=2, spaceAfter=3),
        "cell": ParagraphStyle("cell", parent=body, fontSize=8.4, leading=11, spaceAfter=0),
        "num": ParagraphStyle("num", parent=body, fontSize=8.4, leading=11, spaceAfter=0, alignment=TA_RIGHT),
        "head": ParagraphStyle("head", parent=body, fontName="Helvetica-Bold", fontSize=8.4, leading=11, spaceAfter=0),
        "headnum": ParagraphStyle("headnum", parent=body, fontName="Helvetica-Bold", fontSize=8.4, leading=11, spaceAfter=0,
                                  alignment=TA_RIGHT),
        "caption": ParagraphStyle("caption", parent=body, fontSize=8.2, leading=11, textColor=_MUTED, spaceAfter=9),
        "metric": ParagraphStyle("metric", parent=body, fontName="Helvetica-Bold", fontSize=14, leading=18, spaceAfter=0),
    }  # fmt: skip


def _column_widths(rows: list[list[Any]], cols: int, width: float) -> list[float]:
    """Room in proportion to the text, but at least enough for the longest word of each column where that fits."""
    texts = [[cell_text(r[c]) for r in rows if c < len(r)] for c in range(cols)]
    weights = [min(34, max(7, *map(len, column))) for column in texts]
    words = [
        max(stringWidth(w, "Helvetica-Bold" if i == 0 else "Helvetica", 8.4) for i, t in enumerate(column) for w in t.split() or [""]) + 9
        for column in texts
    ]  # fmt: skip
    least = [min(w, width / 3) for w in words]
    spare = width - sum(least)
    if spare < 0:
        return [width * w / sum(least) for w in least]
    wish = [max(0.0, width * w / sum(weights) - m) for w, m in zip(weights, least, strict=True)]
    return [m + (spare * w / sum(wish) if sum(wish) else spare / cols) for m, w in zip(least, wish, strict=True)]


def _esc(text: Any) -> str:
    return cell_text(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def render_pdf(report: Report, path: Path) -> Path:
    s = _styles()
    width = A4[0] - 4 * cm - 12  # the frame keeps 6 points free on each side
    flow: list[Any] = [Paragraph(_esc(report.title), s["title"])]
    if report.subtitle:
        flow.append(Paragraph(_esc(report.subtitle), s["subtitle"]))
    for b in report.blocks:
        if b.kind == "heading":
            flow.append(Paragraph(_esc(b.text), s["h1" if b.level == 1 else "h2"]))
        elif b.kind == "paragraph":
            flow.append(Paragraph(_esc(b.text), s["body"]))
        elif b.kind == "bullets":
            flow.extend(Paragraph(_esc(i), s["bullet"], bulletText="•") for i in b.items)
            flow.append(Spacer(1, 5))
        elif b.kind == "table" and b.rows:
            cols = max(len(r) for r in b.rows)
            numeric = [
                len(b.rows) > 1 and all(is_numeric(r[c]) or r[c] in (None, "") for r in b.rows[1:] if c < len(r))
                for c in range(cols)
            ]
            data = [
                [
                    Paragraph(_esc(r[c]) if c < len(r) else "", s[("headnum" if numeric[c] else "head") if i == 0
                                                                  else ("num" if numeric[c] else "cell")])
                    for c in range(cols)
                ]
                for i, r in enumerate(b.rows)
            ]  # fmt: skip
            table = Table(data, colWidths=_column_widths(b.rows, cols, width), repeatRows=1)
            table.setStyle(
                TableStyle(
                    [
                        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#eef1f5")),
                        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#d3d9e0")),
                        ("VALIGN", (0, 0), (-1, -1), "TOP"),
                        ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                        ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
                        ("LEFTPADDING", (0, 0), (-1, -1), 4),
                        ("RIGHTPADDING", (0, 0), (-1, -1), 4),
                    ]
                )
            )
            flow.append(table)
            flow.append(Paragraph(_esc(b.caption), s["caption"]) if b.caption else Spacer(1, 10))
        elif b.kind == "image":
            with PILImage.open(b.path) as img:
                ratio = img.height / img.width
            w = min(width, 15.5 * cm)
            flow.append(Image(b.path, width=w, height=w * ratio))
            flow.append(Paragraph(_esc(b.caption), s["caption"]) if b.caption else Spacer(1, 8))
        elif b.kind == "metrics":
            t = Table(
                [
                    [Paragraph(_esc(k), s["caption"]) for k, _ in b.metrics],
                    [Paragraph(_esc(v), s["metric"]) for _, v in b.metrics],
                ],
                colWidths=[width / len(b.metrics)] * len(b.metrics),
            )
            t.setStyle(TableStyle([
                ("LINEABOVE", (0, 0), (-1, 0), 0.4, colors.HexColor("#d3d9e0")),
                ("LINEBELOW", (0, -1), (-1, -1), 0.4, colors.HexColor("#d3d9e0")),
                ("BOTTOMPADDING", (0, 0), (-1, 0), 0), ("TOPPADDING", (0, 1), (-1, 1), 0),
                ("BOTTOMPADDING", (0, 1), (-1, 1), 7), ("LEFTPADDING", (0, 0), (-1, -1), 2),
            ]))  # fmt: skip
            flow.extend([t, Spacer(1, 10)])
        elif b.kind == "page_break":
            flow.append(PageBreak())

    def footer(canvas: Any, doc: Any) -> None:
        canvas.saveState()
        canvas.setFont("Helvetica", 8)
        canvas.setFillColor(_MUTED)
        canvas.drawString(2 * cm, 1.1 * cm, report.title[:90])
        canvas.drawRightString(A4[0] - 2 * cm, 1.1 * cm, str(doc.page))
        canvas.restoreState()

    SimpleDocTemplate(
        str(_new(path)), pagesize=A4, leftMargin=2 * cm, rightMargin=2 * cm, topMargin=1.8 * cm, bottomMargin=2 * cm,
        title=report.title, author=report.author,
    ).build(flow, onFirstPage=footer, onLaterPages=footer)  # fmt: skip
    return path
