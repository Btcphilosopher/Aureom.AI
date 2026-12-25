"""One structure, two forms: a self-contained HTML page and a PDF."""

from __future__ import annotations

import html
import io
import math
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from genii_energy import __version__
from genii_energy.model.components import Bus, Line, Transformer
from genii_energy.model.system import EnergySystem
from genii_energy.nlp.answers import capacities
from genii_energy.reports.charts import draw
from genii_energy.security.roles import MEANING
from genii_energy.studies.core import StudyResult, count, fmt

ROWS = 25
MARK = {"pass": "Passed", "warning": "Warning", "fail": "Failed", "info": "Note"}


@dataclass
class Part:
    """A study in the report, with the reason it is there."""

    result: StudyResult
    title: str = ""
    text: str = ""
    run_id: str = ""


@dataclass
class ReportInput:
    title: str
    author: str
    organisation: str
    parts: list[Part]
    system: EnergySystem | None = None
    version: int | None = None
    maturity: str = "conceptual"
    introduction: str = ""
    figures: list[tuple[str, Callable[[str], bytes]]] = field(default_factory=list)
    """Extra drawings with captions. Each gives its bytes as `svg` or `png`"""
    made: datetime = field(default_factory=lambda: datetime.now(UTC))


def shown(v: Any, unit: str = "") -> str:
    if v is None:
        return "–"
    if isinstance(v, bool):
        return "yes" if v else "no"
    if isinstance(v, int | float):
        if not math.isfinite(v):
            return "–"
        # Voltage and frequency stay close to their nominal value, so the decimals carry the message.
        return f"{v:.3f}" if (unit == "pu" and abs(v) < 10) or unit == "Hz" else fmt(v)
    if isinstance(v, list):
        return ", ".join(shown(x) for x in v[:12]) + (" …" if len(v) > 12 else "")
    if isinstance(v, dict):
        return ", ".join(f"{k}: {shown(x)}" for k, x in list(v.items())[:8])
    s = str(v)
    return s[:16].replace("T", " ") if len(s) >= 19 and s[4:5] == "-" and s[10:11] == "T" else s


def findings(r: ReportInput) -> list[tuple[str, str]]:
    """Every check that did not pass, with the study it belongs to."""
    return [(p.title or p.result.title, f"{c.label}: {c.detail}" if c.detail else c.label) for p in r.parts for c in p.result.checks if c.status in ("fail", "warning")]


def notes(r: ReportInput) -> dict[str, list[str]]:
    limits, assumed = [], []
    for p in r.parts:
        assumed += p.result.assumptions
        limits += p.result.limitations
    return {"assumptions": list(dict.fromkeys(assumed)), "limitations": list(dict.fromkeys(limits))}


def standing(r: ReportInput) -> str:
    text = f"Status: {r.maturity.replace('_', ' ')}. {MEANING[r.maturity]}"
    if r.system and r.system.synthetic:
        text += " The model is synthetic and represents no real network."
    return text + " This report is no design approval and no basis for operating a network."


def model_rows(s: EnergySystem) -> list[tuple[str, str]]:
    rows = [("Components", str(len(s.components)))]
    rows += [("Voltage levels", ", ".join(f"{v:g} kV" for v in sorted({b.v_nom_kv for b in s.of(Bus)}, reverse=True)) or "–")]
    rows += [("Lines", f"{sum(1 for _ in s.of(Line))}, {fmt(sum(x.length_km for x in s.of(Line)))} km"), ("Transformers", str(sum(1 for _ in s.of(Transformer))))]
    rows += [(k, f"{fmt(v)} MW") for k, v in sorted(capacities(s).items(), key=lambda t: -t[1])]
    return rows


# --- HTML ---

CSS = """
:root{color-scheme:light}
*{box-sizing:border-box}
body{font:15px/1.55 "IBM Plex Sans",system-ui,-apple-system,"Segoe UI",sans-serif;color:#17202e;margin:0;background:#eef1f5}
main{max-width:920px;margin:0 auto;background:#fff;padding:56px 64px}
h1{font-size:30px;line-height:1.2;margin:0 0 6px;text-wrap:balance}
h2{font-size:20px;margin:44px 0 8px;padding-top:18px;border-top:1px solid #d5dce6}
h3{font-size:14px;margin:22px 0 6px}
.meta{color:#5b6677;margin:0 0 20px}
.standing{border:1px solid #c5a24a;background:#fdf8ea;padding:10px 14px;border-radius:4px}
.kpis{display:grid;grid-template-columns:repeat(auto-fill,minmax(170px,1fr));gap:1px;background:#d5dce6;border:1px solid #d5dce6;margin:14px 0}
.kpis div{background:#fff;padding:9px 12px}.kpis span{display:block;color:#5b6677;font-size:12.5px}.kpis b{font-size:18px;font-weight:600}
.wide{overflow-x:auto}
table{border-collapse:collapse;width:100%;font-size:13px;margin:6px 0 10px}
th{text-align:left;color:#5b6677;font-weight:600;border-bottom:1px solid #aab4c3;padding:5px 8px;vertical-align:bottom}
td{border-bottom:1px solid #e6eaf0;padding:4px 8px}.n{text-align:right;font-variant-numeric:tabular-nums}.over{font-weight:700;color:#a32222}
figure{margin:14px 0;break-inside:avoid}figure svg{width:100%;height:auto}figcaption{font-size:13px;color:#5b6677}
.pass{color:#1d6b2f}.warning{color:#8a5a00}.fail{color:#a32222}.info{color:#5b6677}
ul{padding-left:20px}.small{font-size:13px;color:#5b6677;overflow-wrap:anywhere}
@media(max-width:700px){main{padding:24px 18px}}
@media print{body{background:#fff}main{padding:0;max-width:none}h2{break-after:avoid}tr{break-inside:avoid}}
"""


def as_html(r: ReportInput) -> str:
    e = lambda x: html.escape(shown(x) if not isinstance(x, str) else x)  # noqa: E731
    out = [f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{e(r.title)}</title><style>{CSS}</style></head><body><main>']
    out.append(f'<h1>{e(r.title)}</h1><p class="meta">{e(r.organisation)} · {e(r.author)} · {r.made:%d %B %Y, %H:%M} UTC</p><p class="standing">{e(standing(r))}</p>')
    if r.introduction:
        out.append(f"<p>{e(r.introduction)}</p>")
    out.append("<h2>Results in short</h2><ul>")
    out += [f"<li><b>{e(p.title or p.result.title)}.</b> {e(p.result.summary)}</li>" for p in r.parts]
    out.append("</ul>")
    bad = findings(r)
    out.append("<h2>Points that need attention</h2>" + ("<ul>" + "".join(f"<li><b>{e(a)}.</b> {e(b)}</li>" for a, b in bad) + "</ul>" if bad else "<p>All checks passed.</p>"))
    if r.system:
        out.append(f"<h2>Model</h2><p>{e(r.system.name)}{f', version {r.version}' if r.version else ''}. {e(r.system.description)}</p><div class='wide'><table>" + "".join(f"<tr><td>{e(a)}</td><td>{e(b)}</td></tr>" for a, b in model_rows(r.system)) + "</table></div>")
    for caption, figure in r.figures:
        out.append(f"<figure>{_inline(figure('svg'))}<figcaption>{e(caption)}</figcaption></figure>")
    for n, p in enumerate(r.parts, 1):
        x = p.result
        out.append(f"<h2>{n}. {e(p.title or x.title)}</h2>")
        if p.text:
            out.append(f"<p>{e(p.text)}</p>")
        out.append(f"<p>{e(x.summary)}</p>")
        if x.kpis:
            out.append('<div class="kpis">' + "".join(f"<div><span>{e(k.label)}</span><b>{e(shown(k.value, k.unit))}</b> {e(k.unit)}</div>" for k in x.kpis[:12]) + "</div>")
        for ch in x.charts[:4]:
            out.append(f"<h3>{e(ch.title)}</h3><figure>{_inline(draw(ch))}" + (f"<figcaption>{e(ch.note)}</figcaption>" if ch.note else "") + "</figure>")
        for t in x.tables[:4]:
            out.append(f'<h3>{e(t.title)}</h3><div class="wide"><table><tr>' + "".join(f'<th class="{"n" if _numeric(t.rows, c.key) else ""}">{e(c.label)}{f", {e(c.unit)}" if c.unit else ""}</th>' for c in t.columns) + "</tr>")
            for row in t.rows[:ROWS]:
                out.append("<tr>" + "".join(_cell(row.get(c.key), c.limit, c.unit) for c in t.columns) + "</tr>")
            out.append("</table></div>" + (f'<p class="small">The first {ROWS} of {len(t.rows)} rows. The study record holds all of them.</p>' if len(t.rows) > ROWS else ""))
        out.append("<h3>Checks</h3><ul>" + "".join(f'<li><b class="{c.status}">{MARK[c.status]}.</b> {e(c.label)}{f": {e(c.detail)}" if c.detail else ""}</li>' for c in x.checks) + "</ul>")
        out.append(f'<p class="small">{e(provenance(p))}</p>')
    more = notes(r)
    for title, key in (("Assumptions", "assumptions"), ("Limits of the calculations", "limitations")):
        if more[key]:
            out.append(f"<h2>{title}</h2><ul>" + "".join(f"<li>{e(a)}</li>" for a in more[key]) + "</ul>")
    out.append(f'<p class="small">Made by GENII Energy {__version__} from stored study records. {count(len(r.parts), "study", "studies")}.</p></main></body></html>')
    return "".join(out)


def provenance(p: Part) -> str:
    x = p.result
    given = ", ".join(f"{k} = {shown(v)}" for k, v in x.inputs.items() if v not in (None, [], {}, ""))
    return (
        f"Record {p.run_id or 'not stored'}. Engine: {x.engine.name} {x.engine.version}, {x.engine.method}. Ran {x.started_at:%d %b %Y %H:%M} UTC in {x.seconds:.2g} s. " if x.started_at else ""
    ) + (f"Model SHA-256 {x.model_digest[:16]}. " if x.model_digest else "") + f"Inputs: {given or 'defaults'}."


def _numeric(rows: list[dict[str, Any]], key: str) -> bool:
    v = next((r.get(key) for r in rows if r.get(key) is not None), None)
    return isinstance(v, int | float) and not isinstance(v, bool)


def _cell(v: Any, limit: float | None, unit: str = "") -> str:
    number = isinstance(v, int | float) and not isinstance(v, bool)
    over = number and limit is not None and v > limit
    return f'<td class="{"n" if number else ""}{" over" if over else ""}">{html.escape(shown(v, unit))}</td>'


def _inline(svg: bytes) -> str:
    text = svg.decode()
    return text[text.index("<svg") :]


# --- PDF ---


def as_pdf(r: ReportInput) -> bytes:
    from reportlab.lib.colors import HexColor
    from reportlab.lib.enums import TA_LEFT
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.pdfbase.pdfmetrics import stringWidth
    from reportlab.platypus import (
        CondPageBreak,
        Image,
        KeepTogether,
        Paragraph,
        SimpleDocTemplate,
        Spacer,
        Table,
        TableStyle,
    )

    regular, bold = _fonts()
    ink, soft, rule = HexColor("#17202e"), HexColor("#5b6677"), HexColor("#d5dce6")
    style = lambda size, **k: ParagraphStyle("s", fontName=k.pop("font", regular), fontSize=size, leading=size * 1.38, textColor=k.pop("colour", ink), alignment=TA_LEFT, **k)  # noqa: E731
    text, small, cell, head = style(9.2, spaceAfter=5), style(7.4, colour=soft, spaceAfter=5), style(7.2), style(7.2, font=bold, colour=soft)
    h1, h2, h3 = style(19, font=bold, spaceAfter=4), style(13, font=bold, spaceBefore=14, spaceAfter=5), style(9.4, font=bold, spaceBefore=8, spaceAfter=3)
    width = A4[0] - 40 * mm
    p = lambda s, st=text: Paragraph(html.escape(shown(s) if not isinstance(s, str) else s), st)  # noqa: E731
    lead = lambda a, b, st=text: Paragraph(f"<b>{html.escape(a)}</b> {html.escape(b)}", st)  # noqa: E731

    def grid(rows: list[list[Any]], widths: list[float] | None = None, header: bool = True) -> Table:
        table = Table(rows, colWidths=widths, repeatRows=1 if header else 0, hAlign="LEFT")
        table.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, rule), ("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 0), (-1, -1), 2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2), ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3)]))
        return table

    banner = Table([[p(standing(r), style(8.6))]], colWidths=[width])
    banner.setStyle(TableStyle([("BOX", (0, 0), (-1, -1), 0.8, HexColor("#c5a24a")), ("BACKGROUND", (0, 0), (-1, -1), HexColor("#fdf8ea")), ("LEFTPADDING", (0, 0), (-1, -1), 8), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6)]))
    body: list[Any] = [p(r.title, h1), p(f"{r.organisation} · {r.author} · {r.made:%d %B %Y, %H:%M} UTC", small), Spacer(1, 4), banner, Spacer(1, 6)]
    if r.introduction:
        body.append(p(r.introduction))
    body.append(p("Results in short", h2))
    body += [lead(f"{x.title or x.result.title}.", x.result.summary) for x in r.parts]
    body.append(p("Points that need attention", h2))
    body += [lead(f"{a}.", b) for a, b in findings(r)] or [p("All checks passed.")]
    if r.system:
        body += [CondPageBreak(60 * mm), p("Model", h2), p(f"{r.system.name}{f', version {r.version}' if r.version else ''}. {r.system.description}"), grid([[p(a, cell), p(b, cell)] for a, b in model_rows(r.system)], [55 * mm, width - 55 * mm], header=False)]
    for caption, figure in r.figures:
        body.append(KeepTogether([Image(io.BytesIO(figure("png")), width=width, height=width * 5.2 / 7.2), p(caption, small)]))
    for n, part in enumerate(r.parts, 1):
        x = part.result
        body += [CondPageBreak(60 * mm), p(f"{n}. {part.title or x.title}", h2)]
        if part.text:
            body.append(p(part.text))
        body.append(p(x.summary))
        if x.kpis:
            cells = [[p(k.label, small), Paragraph(f"<b>{html.escape(shown(k.value, k.unit))}</b> {html.escape(k.unit)}", style(10))] for k in x.kpis[:12]]
            cells += [""] * (-len(cells) % 4)  # type: ignore[list-item]
            body.append(grid([cells[i : i + 4] for i in range(0, len(cells), 4)], [width / 4] * 4, header=False))
        for ch in x.charts[:4]:
            body.append(KeepTogether([p(ch.title, h3), Image(io.BytesIO(draw(ch, "png")), width=width, height=width * 2.9 / 7.2), *([p(ch.note, small)] if ch.note else [])]))
        for t in x.tables[:4]:
            columns = t.columns[:9]
            heads = [f"{c.label}{f', {c.unit}' if c.unit else ''}" for c in columns]
            words = [[shown(row.get(c.key), c.unit) for row in t.rows[:ROWS]] for c in columns]
            wide = lambda s, font: stringWidth(s, font, 7.2) + 7  # noqa: E731
            least = [max(wide(w, f) for s, f in [(h, bold), *((v, regular) for v in col)] for w in s.split() or [""]) for h, col in zip(heads, words, strict=True)]
            full = [max([wide(v, regular) for v in col], default=0.0) for col in words]
            rows = [[p(h, head) for h in heads], *([p(v, cell) for v in line] for line in zip(*words, strict=True))]
            body += [CondPageBreak(34 * mm), p(t.title, h3), grid(rows, share(least, full, width))]
            left = [f"the first {ROWS} of {len(t.rows)} rows" if len(t.rows) > ROWS else "", f"{len(columns)} of {len(t.columns)} columns" if len(t.columns) > 9 else ""]
            if any(left):
                body.append(p("Shown: " + " and ".join(v for v in left if v) + ". The study record holds all of them.", small))
        body += [CondPageBreak(24 * mm), p("Checks", h3)]
        body += [lead(f"{MARK[c.status]}.", f"{c.label}: {c.detail}" if c.detail else c.label, style(8, spaceAfter=1.5)) for c in x.checks]
        body += [Spacer(1, 4), p(provenance(part), small)]
    more = notes(r)
    for title, key in (("Assumptions", "assumptions"), ("Limits of the calculations", "limitations")):
        if more[key]:
            body += [CondPageBreak(30 * mm), p(title, h2)]
            body += [p(f"– {a}", style(8.6, spaceAfter=2.5, leftIndent=8, firstLineIndent=-8)) for a in more[key]]

    def foot(canvas: Any, document: Any) -> None:
        canvas.setFont(regular, 7.2)
        canvas.setFillColor(soft)
        canvas.drawString(20 * mm, 11 * mm, f"{r.title[:80]} · {r.maturity.replace('_', ' ')}{' · synthetic model' if r.system and r.system.synthetic else ''}")
        canvas.drawRightString(A4[0] - 20 * mm, 11 * mm, str(document.page))

    out = io.BytesIO()
    SimpleDocTemplate(out, pagesize=A4, leftMargin=20 * mm, rightMargin=20 * mm, topMargin=18 * mm, bottomMargin=20 * mm, title=r.title, author=r.author).build(body, onFirstPage=foot, onLaterPages=foot)
    return out.getvalue()


def share(least: list[float], full: list[float], width: float) -> list[float]:
    """Column widths: room for the longest word of each first, and the rest to those whose text is longer than that."""
    if sum(least) >= width:
        return [width * v / sum(least) for v in least]
    wish = [max(f - a, 0.0) for a, f in zip(least, full, strict=True)]
    rest = width - sum(least)
    if sum(wish) >= rest:
        return [a + rest * w / sum(wish) for a, w in zip(least, wish, strict=True)]
    spare = (rest - sum(wish)) / len(least)
    return [a + w + spare for a, w in zip(least, wish, strict=True)]


def _fonts() -> tuple[str, str]:
    """DejaVu ships with matplotlib and has the units, minus signs and accents the text needs."""
    from pathlib import Path

    import matplotlib
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont

    folder = Path(matplotlib.get_data_path()) / "fonts" / "ttf"
    names = pdfmetrics.getRegisteredFontNames()
    if "GeniiSans" not in names:
        pdfmetrics.registerFont(TTFont("GeniiSans", str(folder / "DejaVuSans.ttf")))
        pdfmetrics.registerFont(TTFont("GeniiSans-Bold", str(folder / "DejaVuSans-Bold.ttf")))
        pdfmetrics.registerFontFamily("GeniiSans", normal="GeniiSans", bold="GeniiSans-Bold", italic="GeniiSans", boldItalic="GeniiSans-Bold")
    return "GeniiSans", "GeniiSans-Bold"
