"""PowerPoint automation: decks from reports, template population, native charts and slide restructuring."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.dml.color import RGBColor
from pptx.enum.chart import XL_CHART_TYPE, XL_LEGEND_POSITION
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

from ..core.errors import ValidationFailed
from .charts import SERIES
from .report import Report, cell_text, is_numeric

_INK, _MUTED = RGBColor(0x19, 0x19, 0x19), RGBColor(0x5A, 0x64, 0x70)
_W, _H, _M = Inches(13.333), Inches(7.5), Inches(0.7)


def _text(
    slide: Any, x: Any, y: Any, w: Any, h: Any, text: str, size: float, *, bold: bool = False, color: Any = _INK
) -> Any:
    box = slide.shapes.add_textbox(x, y, w, h)
    frame = box.text_frame
    frame.word_wrap = True
    frame.margin_left = frame.margin_right = 0
    p = frame.paragraphs[0]
    run = p.add_run()
    run.text = text
    run.font.size, run.font.bold, run.font.color.rgb, run.font.name = Pt(size), bold, color, "Calibri"
    return box


class Deck:
    """Builds a 16:9 deck one slide at a time."""

    def __init__(self) -> None:
        self.prs = Presentation()
        self.prs.slide_width, self.prs.slide_height = _W, _H

    def _slide(self, title: str) -> Any:
        slide = self.prs.slides.add_slide(self.prs.slide_layouts[5])  # "Title Only": a real title for navigation
        holder = slide.shapes.title
        holder.left, holder.top, holder.width, holder.height = _M, Inches(0.45), _W - 2 * _M, Inches(0.8)
        holder.text = title
        p = holder.text_frame.paragraphs[0]
        p.alignment = PP_ALIGN.LEFT
        holder.text_frame.vertical_anchor = MSO_ANCHOR.MIDDLE
        for r in p.runs:
            r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(28), True, _INK, "Calibri"
        return slide

    def cover(self, title: str, subtitle: str = "") -> Deck:
        slide = self._slide(title)
        slide.shapes.title.top = Inches(2.7)
        slide.shapes.title.height = Inches(1.2)
        slide.shapes.title.text_frame.paragraphs[0].runs[0].font.size = Pt(40)
        if subtitle:
            _text(slide, _M, Inches(3.95), _W - 2 * _M, Inches(0.8), subtitle, 18, color=_MUTED)
        return self

    def bullets(self, title: str, items: list[str]) -> Deck:
        slide = self._slide(title)
        box = slide.shapes.add_textbox(_M, Inches(1.5), _W - 2 * _M, Inches(5.2))
        frame = box.text_frame
        frame.word_wrap = True
        for i, item in enumerate(items):
            p = frame.paragraphs[0] if i == 0 else frame.add_paragraph()
            r = p.add_run()
            r.text = item
            r.font.size, r.font.color.rgb, r.font.name = Pt(18), _INK, "Calibri"
            p.space_after = Pt(12)
        return self

    def metrics(self, title: str, pairs: list[tuple[str, str]], note: str = "") -> Deck:
        slide = self._slide(title)
        width = Emu(int((_W - 2 * _M) / len(pairs)))
        for i, (label, value) in enumerate(pairs):
            x = Emu(_M + width * i)
            _text(slide, x, Inches(2.2), width, Inches(0.5), label, 14, color=_MUTED)
            _text(slide, x, Inches(2.65), width, Inches(1.0), value, 34, bold=True)
        if note:
            _text(slide, _M, Inches(4.4), _W - 2 * _M, Inches(2), note, 16)
        return self

    def chart(
        self,
        title: str,
        categories: list[str],
        series: dict[str, list[float]],
        *,
        kind: str = "bar",
        fmt: str = "#,##0",
    ) -> Deck:
        slide = self._slide(title)
        data = CategoryChartData()
        data.categories = categories
        for name, values in series.items():
            data.add_series(name, values)
        chart_type = XL_CHART_TYPE.LINE if kind == "line" else XL_CHART_TYPE.COLUMN_CLUSTERED
        frame = slide.shapes.add_chart(chart_type, _M, Inches(1.45), _W - 2 * _M, Inches(5.4), data)
        chart = frame.chart
        chart.font.size, chart.font.name = Pt(13), "Calibri"
        chart.has_title = False
        chart.has_legend = len(series) > 1
        if chart.has_legend:
            chart.legend.position, chart.legend.include_in_layout = XL_LEGEND_POSITION.BOTTOM, False
        for i, s in enumerate(chart.plots[0].series):
            color = RGBColor.from_string(SERIES[i % len(SERIES)].lstrip("#").upper())
            if kind == "line":
                s.format.line.color.rgb, s.format.line.width, s.smooth = color, Pt(2.25), False
            else:
                s.format.fill.solid()
                s.format.fill.fore_color.rgb = color
        if kind != "line":
            chart.plots[0].gap_width = 90
        axis = chart.value_axis
        axis.tick_labels.number_format, axis.tick_labels.number_format_is_linked = fmt, False
        axis.major_gridlines.format.line.color.rgb = RGBColor(0xE4, 0xE4, 0xE4)
        axis.format.line.fill.background()
        return self

    def table(self, title: str, rows: list[list[Any]], *, per_slide: int = 12) -> Deck:
        head, body = rows[0], rows[1:]
        for start in range(0, max(len(body), 1), per_slide):
            part = [head, *body[start : start + per_slide]]
            slide = self._slide(title if start == 0 else f"{title} (continued)")
            shape = slide.shapes.add_table(len(part), len(head), _M, Inches(1.5), _W - 2 * _M, Inches(0.4 * len(part)))
            table = shape.table
            table.horz_banding = False
            for i, row in enumerate(part):
                for j in range(len(head)):
                    cell = table.cell(i, j)
                    cell.text = cell_text(row[j]) if j < len(row) else ""
                    cell.fill.solid()
                    cell.fill.fore_color.rgb = RGBColor(0xEE, 0xF1, 0xF5) if i == 0 else RGBColor(0xFF, 0xFF, 0xFF)
                    p = cell.text_frame.paragraphs[0]
                    if i and is_numeric(row[j] if j < len(row) else ""):
                        p.alignment = PP_ALIGN.RIGHT
                    for r in p.runs:
                        r.font.size, r.font.bold, r.font.color.rgb, r.font.name = Pt(13), i == 0, _INK, "Calibri"
        return self

    def image(self, title: str, path: Path, caption: str = "") -> Deck:
        slide = self._slide(title)
        pic = slide.shapes.add_picture(str(path), _M, Inches(1.45))
        scale = min((_W - 2 * _M) / pic.width, Inches(5.1) / pic.height)
        pic.width, pic.height = Emu(int(pic.width * scale)), Emu(int(pic.height * scale))
        pic.left = Emu(int((_W - pic.width) / 2))
        pic._element.nvPicPr.cNvPr.set("descr", caption or title)
        if caption:
            _text(slide, _M, Inches(6.7), _W - 2 * _M, Inches(0.5), caption, 12, color=_MUTED)
        return self

    def save(self, path: Path) -> Path:
        if path.exists():
            raise ValidationFailed(f"{path.name} already exists; outputs never overwrite existing files")
        path.parent.mkdir(parents=True, exist_ok=True)
        self.prs.save(str(path))
        return path


def render_pptx(report: Report, path: Path) -> Path:
    """One slide per content block, titled by the heading above it."""
    deck = Deck().cover(report.title, report.subtitle)
    heading = report.title
    for b in report.blocks:
        if b.kind == "heading":
            heading = b.text
        elif b.kind == "paragraph" and b.text:
            deck.bullets(heading, [b.text])
        elif b.kind == "bullets":
            deck.bullets(heading, b.items)
        elif b.kind == "table" and b.rows:
            deck.table(b.caption or heading, b.rows)
        elif b.kind == "image":
            deck.image(heading, Path(b.path), b.caption)
        elif b.kind == "metrics":
            deck.metrics(heading, b.metrics)
    return deck.save(path)


def populate_template(
    template: Path, target: Path, values: dict[str, Any], *, allow_missing: bool = False
) -> list[str]:
    """Fill ``{{ token }}`` markers in shapes and tables, keeping formatting."""
    from ..forms.filler import _replace_span
    from ..forms.recognizer import PLACEHOLDER

    if target.exists():
        raise ValidationFailed(f"{target.name} already exists; outputs never overwrite existing files")
    prs = Presentation(str(template))
    text = {k: cell_text(v) for k, v in values.items() if v not in (None, "")}
    filled, missing = set(), set()

    def frames(shapes: Any) -> Any:
        for shape in shapes:
            if shape.shape_type == 6:  # a group
                yield from frames(shape.shapes)
            elif shape.has_text_frame:
                yield shape.text_frame
            elif getattr(shape, "has_table", False) and shape.has_table:
                yield from (cell.text_frame for row in shape.table.rows for cell in row.cells)

    for slide in prs.slides:
        for frame in frames(slide.shapes):
            for p in frame.paragraphs:
                whole = "".join(r.text for r in p.runs)
                for m in reversed(list(PLACEHOLDER.finditer(whole))):
                    if m[1] in text:
                        _replace_span(p, m.start(), m.end(), text[m[1]])
                        filled.add(m[1])
                    else:
                        missing.add(m[1])
    if missing and not allow_missing:
        raise ValidationFailed(
            f"{template.name} needs values for: {', '.join(sorted(missing))}", missing=sorted(missing)
        )
    target.parent.mkdir(parents=True, exist_ok=True)
    prs.save(str(target))
    return sorted(filled)


def restructure(path: Path, target: Path, order: list[int]) -> Path:
    """Keep the listed 1-based slides in the given order; others are removed."""
    if target.exists():
        raise ValidationFailed(f"{target.name} already exists; outputs never overwrite existing files")
    prs = Presentation(str(path))
    ids = prs.slides._sldIdLst
    entries = list(ids)
    if not order or len(set(order)) != len(order) or any(not 1 <= n <= len(entries) for n in order):
        raise ValidationFailed(f"slide numbers must be distinct and between 1 and {len(entries)}")
    for n, entry in enumerate(entries, start=1):
        ids.remove(entry)
        if n not in order:
            prs.part.drop_rel(entry.rId)
    for n in order:
        ids.append(entries[n - 1])
    prs.save(str(target))
    return target


def outline(path: Path) -> list[dict[str, Any]]:
    prs = Presentation(str(path))
    return [
        {
            "slide": i,
            "title": s.shapes.title.text if s.shapes.title is not None else "",
            "charts": sum(1 for sh in s.shapes if sh.has_chart),
            "text": [sh.text_frame.text for sh in s.shapes if sh.has_text_frame and sh != s.shapes.title],
        }
        for i, s in enumerate(prs.slides, start=1)
    ]


__all__ = ["Deck", "outline", "populate_template", "render_pptx", "restructure"]
