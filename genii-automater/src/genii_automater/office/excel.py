"""Excel automation: inspect, clean, consolidate, compare, build and verify workbooks."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

import pandas as pd
from openpyxl import Workbook, load_workbook
from openpyxl.chart import BarChart, LineChart, Reference
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.table import Table, TableStyleInfo
from pydantic import BaseModel, Field
from rapidfuzz import fuzz

from ..core.errors import ValidationFailed, VerificationFailed
from ..documents.values import parse_date, parse_number

INK = "1F2933"
FONT = "Calibri"
HEADER_FILL = PatternFill("solid", fgColor="E8ECF1")
FLAG_FILLS = {"error": PatternFill("solid", fgColor="F9D9D6"), "warning": PatternFill("solid", fgColor="FCEFC7")}
_THIN = Side(style="thin", color="C9D1DA")
MONEY = "#,##0.00;[Red]-#,##0.00"
SERIES = ["257DE0", "F47230", "00B894", "F2A600", "EE7FAC", "008A17", "6A4CE2", "EC4647"]


class Formula(str):
    """Marks text written by GENII itself as a formula. Any other text starting with '=' is stored as text."""


def set_cell(cell: Any, value: Any) -> None:
    """Write data so it can never become a live formula, however it starts."""
    if isinstance(value, Formula):
        cell.value = str(value)
        return
    if isinstance(value, Decimal):
        value = float(value)
    elif isinstance(value, pd.Timestamp):
        value = value.to_pydatetime()
    elif value is not None and not isinstance(value, str | int | float | bool | date | datetime):
        value = str(value)
    if isinstance(value, float) and pd.isna(value):
        value = None
    cell.value = value
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@"):
        cell.data_type = "s"
        cell.quotePrefix = True


# --- reading -------------------------------------------------------------------------------------


class SheetInfo(BaseModel):
    name: str
    rows: int
    columns: int
    header_row: int | None
    headers: list[str]
    types: dict[str, str]
    formulas: dict[str, str] = Field(default_factory=dict)
    visible: bool = True


def _header_row(rows: list[tuple[Any, ...]]) -> int | None:
    """The first row that is mostly distinct text and is followed by a row at least as wide."""
    best: tuple[float, int] | None = None
    for i, row in enumerate(rows[:25]):
        filled = [v for v in row if v not in (None, "")]
        texts = [v for v in filled if isinstance(v, str) and not v.startswith("=")]
        if len(filled) < 2 or len(texts) < len(filled) or len({t.lower() for t in texts}) < len(texts):
            continue
        below = [v for v in (rows[i + 1] if i + 1 < len(rows) else ()) if v not in (None, "")]
        if not below:
            continue
        score = len(filled) + (2 if any(not isinstance(v, str) for v in below) else 0) - i * 0.1
        if best is None or score > best[0]:
            best = (score, i)
    return best[1] if best else None


def inspect_workbook(path: Path) -> list[SheetInfo]:
    wb = load_workbook(path)
    out = []
    for ws in wb.worksheets:
        rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
        head = _header_row(rows)
        headers = [str(v).strip() for v in rows[head] if v not in (None, "")] if head is not None else []
        types: dict[str, str] = {}
        if head is not None:
            for c, name in enumerate(rows[head]):
                if name in (None, ""):
                    continue
                kinds = {type(r[c]).__name__ for r in rows[head + 1 :] if c < len(r) and r[c] is not None}
                types[str(name).strip()] = "/".join(sorted(kinds)) or "empty"
        formulas = {
            c.coordinate: c.value
            for row in ws.iter_rows()
            for c in row
            if isinstance(c.value, str) and c.value.startswith("=") and c.data_type == "f"
        }
        out.append(
            SheetInfo(
                name=ws.title, rows=ws.max_row, columns=ws.max_column, header_row=head + 1 if head is not None else None,
                headers=headers, types=types, formulas=dict(list(formulas.items())[:200]),
                visible=ws.sheet_state == "visible",
            )
        )  # fmt: skip
    return out


def read_table(path: Path, sheet: str | None = None) -> pd.DataFrame:
    """The main table of a worksheet (or CSV), with its header row found automatically."""
    if path.suffix.lower() in (".csv", ".tsv"):
        return pd.read_csv(path, sep=None, engine="python")
    if path.suffix.lower() == ".parquet":
        return pd.read_parquet(path)
    wb = load_workbook(path, data_only=True)
    sheets = [wb[sheet]] if sheet else [ws for ws in wb.worksheets if ws.sheet_state == "visible"]
    best: pd.DataFrame | None = None
    for ws in sheets:
        rows = [tuple(r) for r in ws.iter_rows(values_only=True)]
        head = _header_row(rows)
        if head is None:
            continue
        cols = [(i, str(v).strip()) for i, v in enumerate(rows[head]) if v not in (None, "")]
        data: list[list[Any]] = []
        for r in rows[head + 1 :]:
            values = [r[i] if i < len(r) else None for i, _ in cols]
            if all(v in (None, "") for v in values):
                if data:
                    break  # a blank row ends the table; notes below it are not data
                continue
            data.append(values)
        frame = pd.DataFrame(data, columns=[n for _, n in cols])
        first = frame.columns[0]
        is_total = frame[first].astype(str).str.strip().str.match(r"(?i)^(grand\s+|sub-?)?totals?\b")
        frame = frame[~is_total].reset_index(drop=True)
        if best is None or len(frame) * len(frame.columns) > len(best) * len(best.columns):
            best = frame
    if best is None:
        raise ValidationFailed(f"no table was found in {path.name}")
    return best


# --- cleaning ------------------------------------------------------------------------------------


class CleanReport(BaseModel):
    rows_in: int
    rows_out: int
    duplicates_removed: int = 0
    empty_removed: int = 0
    converted: dict[str, str] = Field(default_factory=dict)
    unreadable: list[dict[str, Any]] = Field(default_factory=list)


def clean_table(frame: pd.DataFrame, *, drop_duplicates: bool = True) -> tuple[pd.DataFrame, CleanReport]:
    """Trim text, read numbers and dates stored as text, drop empty and duplicate rows. Reports what it could not read."""
    report = CleanReport(rows_in=len(frame), rows_out=0)
    df = frame.copy()
    df.columns = [re.sub(r"\s+", " ", str(c)).strip() for c in df.columns]
    for col in df.columns:
        if df[col].dtype == object or pd.api.types.is_string_dtype(df[col]):
            df[col] = (
                df[col]
                .map(lambda v: re.sub(r"\s+", " ", v).strip() or None if isinstance(v, str) else v)
                .astype(object)
            )
    before = len(df)
    df = df.dropna(how="all")
    report.empty_removed = before - len(df)
    for col in df.columns:
        present = df[col].dropna()
        texts = present[present.map(lambda v: isinstance(v, str))]
        if present.empty or texts.empty:
            continue
        numeric = texts.map(lambda v: parse_number(v) if re.fullmatch(r"[\s£€$()\-−+\d.,%]+", v) else None)
        dates = texts.map(lambda v: parse_date(v))
        other = len(present) - len(texts)
        for kind, parsed in (("number", numeric), ("date", dates)):
            ok = parsed.notna().sum()
            same_kind = other == 0 or all(
                isinstance(v, int | float | Decimal) if kind == "number" else isinstance(v, date | datetime)
                for v in present.drop(texts.index)
            )
            if same_kind and (ok + other) / len(present) >= 0.8 and ok:
                if kind == "date" and numeric.notna().sum() >= ok:
                    continue
                for idx, value in parsed.items():
                    if value is None or pd.isna(value) if kind == "number" else value is None:
                        report.unreadable.append({"row": int(idx) + 1, "column": col, "value": texts[idx]})  # type: ignore[call-overload]
                        df.at[idx, col] = None
                    else:
                        df.at[idx, col] = float(value) if kind == "number" else pd.Timestamp(value.value)
                df[col] = pd.to_numeric(df[col]) if kind == "number" else pd.to_datetime(df[col])
                report.converted[col] = kind
                break
    if drop_duplicates:
        before = len(df)
        df = df.drop_duplicates()
        report.duplicates_removed = before - len(df)
    df = df.reset_index(drop=True)
    report.rows_out = len(df)
    return df, report


# --- consolidation -------------------------------------------------------------------------------

_COLUMN_SYNONYMS = [
    {"region", "area", "territory", "sales region"},
    {"month", "period", "date", "sales date", "order date"},
    {"revenue", "sales", "net sales", "turnover", "sales value", "sales gbp", "total sales", "revenue gbp"},
    {"units", "units sold", "quantity", "qty", "volume"},
    {"target", "budget", "plan", "sales target", "target gbp"},
    {"cost", "costs", "cost of sales", "cogs", "cost gbp"},
    {"product", "product line", "category", "product category", "item"},
    {"customer", "client", "account"},
    {"salesperson", "sales rep", "rep", "account manager"},
]


def _norm_col(name: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9 ]", " ", name.lower().replace("£", " gbp "))).strip()


def align_columns(frames: dict[str, pd.DataFrame]) -> tuple[dict[str, dict[str, str]], list[str]]:
    """Rename map per source onto common field names, plus the fields present in every source."""
    canonical: list[tuple[str, set[str]]] = []
    renames: dict[str, dict[str, str]] = {}
    for source, df in frames.items():
        renames[source] = {}
        for col in df.columns:
            norm = _norm_col(str(col))
            group = next((g for g in _COLUMN_SYNONYMS if norm in g), {norm})
            match = next((name for name, g in canonical if g & group or fuzz.ratio(_norm_col(name), norm) >= 92), None)
            if match is None:
                canonical.append((str(col).strip(), group | {norm}))
                match = str(col).strip()
            if match in renames[source].values():
                match = str(col).strip()
            renames[source][str(col)] = match
    common = [n for n, _ in canonical if all(n in r.values() for r in renames.values())]
    return renames, common


class Consolidation(BaseModel):
    model_config = {"arbitrary_types_allowed": True}
    frame: Any
    common_fields: list[str]
    renamed: dict[str, dict[str, str]]
    cleaning: dict[str, CleanReport]
    control_totals: dict[str, dict[str, float]]


def consolidate(paths: list[Path], *, source_column: str = "Source") -> Consolidation:
    """Stack the same kind of table from several workbooks, keeping each row's origin."""
    if not paths:
        raise ValidationFailed("no workbooks were supplied")
    frames, reports = {}, {}
    for p in paths:
        # Rows repeated within a source are kept: identical sales lines can be genuine, and the
        # control totals must agree with the source files.
        frames[p.name], reports[p.name] = clean_table(read_table(p), drop_duplicates=False)
    renames, common = align_columns(frames)
    if not common:
        raise ValidationFailed("the workbooks have no fields in common", files=[p.name for p in paths])
    parts, controls = [], {}
    for name, df in frames.items():
        renamed = df.rename(columns=renames[name])
        controls[name] = {c: round(float(renamed[c].sum()), 2) for c in renamed.select_dtypes("number").columns}
        renamed.insert(0, source_column, name)
        parts.append(renamed)
    frame = pd.concat(parts, ignore_index=True)
    for col in frame.select_dtypes("number").columns:
        total, expected = round(float(frame[col].sum()), 2), round(sum(c.get(col, 0.0) for c in controls.values()), 2)
        if abs(total - expected) > 0.01:
            raise VerificationFailed(f"'{col}' adds up to {total} after consolidation but {expected} in the sources")
    changed = {n: {k: v for k, v in r.items() if k != v} for n, r in renames.items()}
    return Consolidation(frame=frame, common_fields=common, renamed=changed, cleaning=reports, control_totals=controls)


def pivot(
    df: pd.DataFrame, rows: str | list[str], values: list[str], columns: str | None = None,
    agg: Literal["sum", "mean", "count", "min", "max"] = "sum",
) -> pd.DataFrame:  # fmt: skip
    needed = [*([rows] if isinstance(rows, str) else rows), *values, *([columns] if columns else [])]
    if missing := [c for c in needed if c not in df.columns]:
        raise ValidationFailed(f"no such column: {', '.join(missing)}")
    table = pd.pivot_table(df, index=rows, columns=columns, values=values, aggfunc=agg, sort=True, observed=True)
    if isinstance(table.columns, pd.MultiIndex):
        table.columns = [
            " ".join(str(p) for p in reversed(c)) if len(values) > 1 else str(c[-1]) for c in table.columns
        ]
    return table.reset_index()


# --- writing -------------------------------------------------------------------------------------


def autosize(ws: Any, limit: int = 46) -> None:
    for column in ws.columns:
        longest = max((len(f"{c.value:,.2f}" if isinstance(c.value, float) else str(c.value)) for c in column
                       if c.value is not None and not str(c.value).startswith("=")), default=8)  # fmt: skip
        formula = any(str(c.value).startswith("=") for c in column)
        ws.column_dimensions[get_column_letter(column[0].column)].width = min(
            max(longest + 3, 15 if formula else 11), limit
        )
    ws.page_setup.orientation, ws.page_setup.paperSize = "landscape", ws.PAPERSIZE_A4
    ws.page_setup.fitToWidth, ws.page_setup.fitToHeight, ws.sheet_properties.pageSetUpPr.fitToPage = 1, 0, True


def write_table(
    ws: Any, df: pd.DataFrame, *, top: int = 1, left: int = 1, name: str | None = None, totals: list[str] | None = None,
    formats: dict[str, str] | None = None,
) -> int:  # fmt: skip
    """Write a frame with a styled header. ``totals`` adds a row of live SUM formulas. Returns the last row used."""
    formats = formats or {}
    for j, col in enumerate(df.columns):
        cell = ws.cell(top, left + j)
        set_cell(cell, str(col))
        cell.font, cell.fill = Font(name=FONT, bold=True, color=INK), HEADER_FILL
        cell.border = Border(bottom=_THIN)
        numeric = len(df) > 0 and all(isinstance(v, int | float | Formula) or v is None for v in df.iloc[:, j])
        cell.alignment = Alignment(vertical="center", wrap_text=True, horizontal="right" if numeric else None)
    for i, row in enumerate(df.itertuples(index=False), start=top + 1):
        for j, value in enumerate(row):
            cell = ws.cell(i, left + j)
            set_cell(cell, value)
            col = str(df.columns[j])
            if col in formats:
                cell.number_format = formats[col]
            elif isinstance(cell.value, float) or isinstance(value, Formula):
                cell.number_format = MONEY
            elif isinstance(cell.value, datetime | date):
                cell.number_format = "dd mmm yyyy"
    last = top + len(df)
    if name and len(df):
        ref = f"{get_column_letter(left)}{top}:{get_column_letter(left + len(df.columns) - 1)}{last}"
        table = Table(displayName=re.sub(r"\W", "_", name), ref=ref)
        table.tableStyleInfo = TableStyleInfo(name="TableStyleLight1", showRowStripes=True)
        ws.add_table(table)
    if totals and len(df):
        last += 1
        label = ws.cell(last, left, "Total")
        label.font = Font(name=FONT, bold=True)
        for col in totals:
            j = left + list(df.columns).index(col)
            letter = get_column_letter(j)
            cell = ws.cell(last, j)
            set_cell(cell, Formula(f"=SUM({letter}{top + 1}:{letter}{last - 1})"))
            cell.font = Font(name=FONT, bold=True)
            cell.number_format = formats.get(col, MONEY)
        for j in range(left, left + len(df.columns)):
            ws.cell(last, j).border = Border(top=_THIN)
    return last


def add_chart(
    ws: Any, *, kind: Literal["bar", "line"], title: str, top: int, categories_col: int, value_cols: list[int],
    rows: int, anchor: str, sheet: Any = None, number_format: str = "#,##0",
) -> None:  # fmt: skip
    data_sheet = sheet or ws
    chart: Any = BarChart() if kind == "bar" else LineChart()
    chart.title, chart.height, chart.width = title, 8.5, 17
    for c in value_cols:
        chart.add_data(Reference(data_sheet, min_col=c, min_row=top, max_row=top + rows), titles_from_data=True)
    chart.set_categories(Reference(data_sheet, min_col=categories_col, min_row=top + 1, max_row=top + rows))
    for i, series in enumerate(chart.series):
        color = SERIES[i % len(SERIES)]
        if kind == "bar":
            series.graphicalProperties.solidFill = color
        else:
            series.graphicalProperties.line.solidFill = color
            series.graphicalProperties.line.width = 25400
            series.smooth = False
    chart.y_axis.numFmt, chart.y_axis.majorGridlines.spPr = number_format, None
    chart.x_axis.delete = chart.y_axis.delete = False
    if len(chart.series) == 1:
        chart.legend = None
    else:
        chart.legend.position = "b"
    if kind == "bar":
        chart.gapWidth = 80
    ws.add_chart(chart, anchor)


def new_workbook(first_sheet: str) -> tuple[Workbook, Any]:
    wb = Workbook()
    ws = wb.active
    assert ws is not None
    ws.title = first_sheet
    return wb, ws


def save_new(wb: Workbook, path: Path) -> Path:
    """Save without ever replacing an existing file."""
    if path.exists():
        raise ValidationFailed(f"{path.name} already exists; outputs never overwrite existing files")
    path.parent.mkdir(parents=True, exist_ok=True)
    wb.save(path)
    return path


# --- checking ------------------------------------------------------------------------------------


def compare_workbooks(a: Path, b: Path, *, tolerance: float = 0.0) -> dict[str, Any]:
    left, right = load_workbook(a, data_only=True), load_workbook(b, data_only=True)
    changes: list[dict[str, Any]] = []
    for name in [s for s in left.sheetnames if s in right.sheetnames]:
        x, y = left[name], right[name]
        for r in range(1, max(x.max_row, y.max_row) + 1):
            for c in range(1, max(x.max_column, y.max_column) + 1):
                v, w = x.cell(r, c).value, y.cell(r, c).value
                if v == w:
                    continue
                if isinstance(v, int | float) and isinstance(w, int | float) and abs(v - w) <= tolerance:
                    continue
                changes.append({"sheet": name, "cell": f"{get_column_letter(c)}{r}", "before": v, "after": w})
    return {
        "only_in_first": [s for s in left.sheetnames if s not in right.sheetnames],
        "only_in_second": [s for s in right.sheetnames if s not in left.sheetnames],
        "changes": changes,
        "identical": not changes and left.sheetnames == right.sheetnames,
    }


def find_formula_errors(path: Path) -> list[dict[str, str]]:
    wb = load_workbook(path, data_only=True)
    return [
        {"sheet": ws.title, "cell": c.coordinate, "error": str(c.value)}
        for ws in wb.worksheets
        for row in ws.iter_rows()
        for c in row
        if c.data_type == "e"
        or (isinstance(c.value, str) and re.fullmatch(r"#(REF|DIV/0|VALUE|NAME\?|N/A|NUM|NULL)!?", c.value))
    ]


def recalculate(path: Path, workdir: Path) -> Path:
    """Evaluate every formula with LibreOffice and return a copy holding the computed values."""
    from .convert import convert

    return convert(path, "xlsx", workdir)


def verify_totals(path: Path, expected: dict[str, float], workdir: Path, *, tolerance: float = 0.01) -> dict[str, Any]:
    """Compare formula results, computed independently by LibreOffice, with expected values.

    ``expected`` maps ``Sheet!A1`` to a number.
    """
    calculated = recalculate(path, workdir)
    wb = load_workbook(calculated, data_only=True)
    checks = []
    for ref, want in expected.items():
        sheet, _, cell = ref.rpartition("!")
        found = wb[sheet][cell].value
        ok = isinstance(found, int | float) and abs(found - want) <= tolerance
        checks.append({"cell": ref, "expected": want, "found": found, "ok": ok})
    errors = find_formula_errors(calculated)
    return {"ok": all(c["ok"] for c in checks) and not errors, "checks": checks, "formula_errors": errors}
