"""CSV / Excel / PDF export rendering."""
from __future__ import annotations

import csv
import io
import re
from datetime import date
from typing import Any

from fastapi.responses import Response

from app.services.pdf import table_pdf

MEDIA = {
    "csv": "text/csv; charset=utf-8",
    "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    "pdf": "application/pdf",
}


_PLAIN_NUMBER = re.compile(r"^[+-]?\d+(\.\d+)?$")


def _safe_cell(v: Any) -> Any:
    """Neutralise spreadsheet formula injection (OWASP): prefix text that a spreadsheet would evaluate."""
    if isinstance(v, str) and v[:1] in {"=", "+", "-", "@", "\t", "\r"} and not _PLAIN_NUMBER.match(v):
        return "'" + v
    return v


def render(fmt: str, title: str, headers: list[str], rows: list[list[Any]], *, confidential: bool,
           note: str | None = None) -> Response:
    if fmt not in MEDIA:
        fmt = "csv"
    stem = f"{title.lower().replace(' ', '-').replace('/', '-')}-{date.today().isoformat()}"
    if fmt == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        if note:
            w.writerow([f"# {note}"])
        w.writerow(headers)
        for r in rows:
            w.writerow([_safe_cell(c) for c in r])
        body = buf.getvalue().encode("utf-8-sig")
    elif fmt == "xlsx":
        from openpyxl import Workbook
        from openpyxl.styles import Font, PatternFill

        wb = Workbook()
        ws = wb.active
        ws.title = title[:31]
        start = 1
        if note:
            ws.cell(row=1, column=1, value=note).font = Font(italic=True, size=9)
            start = 2
        for i, h in enumerate(headers, 1):
            c = ws.cell(row=start, column=i, value=h)
            c.font = Font(bold=True, color="FFFFFF")
            c.fill = PatternFill("solid", fgColor="14213D")
        for r_i, r in enumerate(rows, start + 1):
            for c_i, v in enumerate(r, 1):
                ws.cell(row=r_i, column=c_i, value=_safe_cell(v))
        for i in range(1, len(headers) + 1):
            ws.column_dimensions[ws.cell(row=start, column=i).column_letter].width = 18
        ws.freeze_panes = ws.cell(row=start + 1, column=1)
        out = io.BytesIO()
        wb.save(out)
        body = out.getvalue()
    else:
        body = table_pdf(title, headers, [[("" if c is None else c) for c in r] for r in rows], confidential, note)
    return Response(content=body, media_type=MEDIA[fmt],
                    headers={"Content-Disposition": f'attachment; filename="{stem}.{fmt}"',
                             "Cache-Control": "no-store"})
