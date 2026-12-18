"""PDF rendering (transcripts, transfer packages, tabular reports) using ReportLab."""
from __future__ import annotations

import io
from datetime import date
from typing import Any

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

NAVY = colors.HexColor("#14213d")
STEEL = colors.HexColor("#3d5a80")
GREY = colors.HexColor("#f1f3f5")

_styles = getSampleStyleSheet()
H1 = ParagraphStyle("h1", parent=_styles["Heading1"], textColor=NAVY, fontSize=16, spaceAfter=4)
H2 = ParagraphStyle("h2", parent=_styles["Heading2"], textColor=STEEL, fontSize=12, spaceBefore=8, spaceAfter=4)
BODY = ParagraphStyle("body", parent=_styles["BodyText"], fontSize=9, leading=12)
SMALL = ParagraphStyle("small", parent=BODY, fontSize=7.5, textColor=colors.HexColor("#555555"))


def _header(canvas, doc, title: str, confidential: bool):  # noqa: ANN001
    canvas.saveState()
    w, h = doc.pagesize
    canvas.setFillColor(NAVY)
    canvas.rect(0, h - 14 * mm, w, 14 * mm, stroke=0, fill=1)
    canvas.setFillColor(colors.white)
    canvas.setFont("Helvetica-Bold", 10)
    canvas.drawString(12 * mm, h - 9 * mm, "PHILOSOPHER'S COLLEGE LONDON — SCHOOL REGISTER")
    canvas.setFont("Helvetica", 8)
    canvas.drawRightString(w - 12 * mm, h - 9 * mm, title)
    canvas.setFillColor(colors.HexColor("#666666"))
    canvas.setFont("Helvetica", 7)
    footer = f"Generated {date.today().isoformat()} · Page {doc.page}"
    if confidential:
        footer = "CONFIDENTIAL — contains personal data of a child. Handle under UK GDPR / DPA 2018. · " + footer
    canvas.drawString(12 * mm, 8 * mm, footer)
    canvas.restoreState()


def _table(rows: list[list[Any]], widths: list[float] | None = None) -> Table:
    data = [[Paragraph(str(c) if c is not None else "—", BODY) for c in r] for r in rows]
    t = Table(data, colWidths=widths, repeatRows=1)
    t.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), GREY),
        ("TEXTCOLOR", (0, 0), (-1, 0), NAVY),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d5dd")),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
    ]))
    return t


def _build(story: list, title: str, confidential: bool = True, wide: bool = False) -> bytes:
    buf = io.BytesIO()
    size = landscape(A4) if wide else A4
    doc = SimpleDocTemplate(buf, pagesize=size, topMargin=22 * mm, bottomMargin=16 * mm, leftMargin=12 * mm,
                            rightMargin=12 * mm, title=title, author="Philosopher's College London")
    doc.build(story, onFirstPage=lambda c, d: _header(c, d, title, confidential),
              onLaterPages=lambda c, d: _header(c, d, title, confidential))
    return buf.getvalue()


def transcript_pdf(t: dict[str, Any]) -> bytes:
    s = t["student"]
    story: list = [
        Paragraph("Academic Transcript", H1),
        Paragraph(f"<b>Child ID:</b> {s['child_id']} &nbsp;&nbsp; <b>Name:</b> {s['name']} &nbsp;&nbsp; "
                  f"<b>Date of birth:</b> {s['date_of_birth']}", BODY),
        Spacer(1, 4),
    ]
    if t.get("demo"):
        story.append(Paragraph("<b>DEMONSTRATION DATA — fictional pupil, not a real record.</b>", BODY))
    story.append(Paragraph("Educational journey", H2))
    story.append(_table(
        [["Academic year", "School", "Year group", "Class", "Attendance", "Status"]]
        + [[e["academic_year"], e["school"], e["year_group"], e.get("class_name"),
            f"{e['attendance_pct']}%" if e.get("attendance_pct") is not None else None, e["status"]]
           for e in t["timeline"]]
    ))
    if t["examinations"]:
        story.append(Paragraph("Examination results", H2))
        story.append(_table([["Series", "Qualification", "Subject", "Grade", "Awarding body"]]
                            + [[e["series"], e["qualification"], e["subject"], e["grade"], e.get("awarding_body")]
                               for e in t["examinations"]]))
    if t["assessments"]:
        story.append(Paragraph("Assessment summary", H2))
        story.append(_table([["Year", "Subject", "Assessment", "Date", "Result"]]
                            + [[a["academic_year"], a["subject"], a["title"], a["date"], a["result"]]
                               for a in t["assessments"]]))
    if t["achievements"]:
        story.append(Paragraph("Awards and achievements", H2))
        story.append(_table([["Date", "Category", "Title", "Issuer"]]
                            + [[a["date"], a["category"], a["title"], a.get("issuer")] for a in t["achievements"]]))
    story.append(Spacer(1, 8))
    story.append(Paragraph(
        "This transcript is produced from the permanent educational record held against the Child ID above. "
        "Only records the issuing user is authorised to view are included.", SMALL))
    return _build(story, f"Transcript {s['child_id']}")


def transfer_package_pdf(p: dict[str, Any]) -> bytes:
    meta = p["package"]
    story: list = [
        Paragraph(f"Pupil Transfer Package — {meta['transfer_number']}", H1),
        Paragraph(f"<b>From:</b> {meta.get('sending_school')} &nbsp; <b>To:</b> {meta.get('receiving_school')} "
                  f"({meta.get('receiving_country') or 'UK'})", BODY),
        Paragraph(f"<b>Purpose:</b> {meta['purpose']}", BODY),
        Paragraph(f"<b>Categories shared:</b> {', '.join(meta['categories'])}", BODY),
        Paragraph(meta["notice"], SMALL),
    ]
    if "identity" in p:
        i = p["identity"]
        story += [Paragraph("Identity", H2), _table([["Field", "Value"]] + [[k.replace("_", " ").title(), v]
                                                                           for k, v in i.items()])]
    if "contacts" in p:
        story += [Paragraph("Contacts", H2), _table([["Name", "Relationship", "PR", "Phone", "Email"]] + [
            [c["name"], c["relationship"], "Yes" if c["parental_responsibility"] else "No", c["phone"], c["email"]]
            for c in p["contacts"]])]
    if "enrolment_history" in p:
        story += [Paragraph("Enrolment history at sending school", H2), _table(
            [["Year", "Year group", "Class", "Start", "End"]]
            + [[e["academic_year"], e["year_group"], e["class"], e["start"], e["end"]] for e in p["enrolment_history"]])]
    if "attendance" in p:
        story += [Paragraph("Attendance", H2), _table(
            [["Year", "Possible sessions", "Attendance %", "Authorised", "Unauthorised"]]
            + [[a["label"], a["possible_sessions"], a["attendance_pct"], a["authorised_absences"],
                a["unauthorised_absences"]] for a in p["attendance"]])]
    if "examinations" in p:
        story += [Paragraph("Examination results", H2), _table(
            [["Series", "Qualification", "Subject", "Grade"]]
            + [[e["series"], e["qualification"], e["subject"], e["grade"]] for e in p["examinations"]])]
    if "reports" in p:
        story.append(Paragraph("Reports", H2))
        for r in p["reports"]:
            story.append(Paragraph(f"<b>{r['title']}</b>: {r.get('class_teacher_comment') or ''}", BODY))
    if "support_arrangements" in p:
        story += [Paragraph("Educational support arrangements", H2), _table(
            [["Category", "Arrangement", "Since", "Status"]]
            + [[s["category"], s["title"], s["start"], s["status"]] for s in p["support_arrangements"]])]
    return _build(story, f"Transfer {meta['transfer_number']}")


def table_pdf(title: str, headers: list[str], rows: list[list[Any]], confidential: bool, note: str | None = None) -> bytes:
    story: list = [Paragraph(title, H1)]
    if note:
        story.append(Paragraph(note, SMALL))
    story.append(Spacer(1, 4))
    chunk = 400
    for i in range(0, max(len(rows), 1), chunk):
        if i:
            story.append(PageBreak())
        story.append(_table([headers] + rows[i:i + chunk]))
    return _build(story, title, confidential=confidential, wide=len(headers) > 6)
