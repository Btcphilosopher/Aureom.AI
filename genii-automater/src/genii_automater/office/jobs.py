"""Whole office tasks built from the smaller tools: the invoice register and the performance report."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any

import pandas as pd

from ..core.errors import ValidationFailed
from ..documents.extraction import Invoice
from . import charts, excel
from .excel import Formula
from .report import Report

SYMBOLS = {"GBP": "£", "EUR": "€", "USD": "$"}


def money(value: float | None, currency: str = "GBP") -> str:
    if value is None:
        return ""
    return f"{'-' if value < 0 else ''}{SYMBOLS.get(currency, currency + ' ')}{abs(value):,.2f}"


# --- invoices ------------------------------------------------------------------------------------

STATUS = {"ok": "Checked", "review": "Review", "exception": "Exception"}


def _amount(inv: Invoice, name: str) -> float | None:
    value = getattr(inv, name)
    return None if value is None else float(value)


def invoice_register(invoices: list[Invoice], path: Path) -> dict[str, float]:
    """Write the consolidated workbook. Returns the cells whose computed value can be checked, with expected values."""
    if not invoices:
        raise ValidationFailed("there are no invoices to consolidate")
    wb, summary = excel.new_workbook("Summary")
    register = wb.create_sheet("Invoices")
    columns = ["Supplier", "Invoice number", "Invoice date", "Due date", "Purchase order", "Currency", "Net", "Tax", "Gross",
               "Status", "Confidence", "Source file"]  # fmt: skip
    rows = [
        [i.supplier, i.invoice_number, _day(i.invoice_date), _day(i.due_date), i.purchase_order, i.currency, _amount(i, "net_amount"),
         _amount(i, "tax_amount"), _amount(i, "gross_amount"), STATUS[i.status], i.confidence, i.source_document]
        for i in invoices
    ]  # fmt: skip
    n = len(rows)
    excel.write_table(
        register, pd.DataFrame(rows, columns=columns, dtype=object), name="Invoices", formats={"Confidence": "0%"}
    )
    items = wb.create_sheet("Line items")
    lines = [
        [i.supplier, i.invoice_number, li.description, li.quantity, li.unit_price, li.amount, i.currency] for i in invoices for li in i.line_items
    ]  # fmt: skip
    excel.write_table(
        items, pd.DataFrame(lines, columns=["Supplier", "Invoice number", "Description", "Quantity", "Unit price", "Amount", "Currency"], dtype=object),
        name="LineItems", formats={"Quantity": "#,##0.##"},
    )  # fmt: skip
    issues = wb.create_sheet("Exceptions")
    found = [
        [i.supplier, i.invoice_number, "Error" if x.severity == "error" else "Warning", x.message, i.source_document]
        for i in invoices for x in i.issues
    ]  # fmt: skip
    excel.write_table(issues, pd.DataFrame(found, columns=["Supplier", "Invoice number", "Severity", "What was found", "Source file"], dtype=object), name="Exceptions")  # fmt: skip

    expected: dict[str, float] = {}
    excel.set_cell(summary["A1"], "Invoice summary")
    summary["A1"].font = excel.Font(name=excel.FONT, bold=True, size=14)
    excel.set_cell(
        summary["A2"],
        "Totals are formulas over the Invoices sheet. Only invoices that passed every check are counted as payable.",
    )
    header = ["Currency", "Invoices", "Net", "Tax", "Gross", "Awaiting review", "Held as exceptions"]
    top = 4
    currencies = sorted({i.currency or "Unknown" for i in invoices})
    area = {
        c: f"Invoices!${col}$2:${col}${n + 1}"
        for c, col in {"cur": "F", "net": "G", "tax": "H", "gross": "I", "status": "J"}.items()
    }
    table = []
    for k, cur in enumerate(currencies, start=top + 1):
        test = f'{area["cur"]},A{k},{area["status"]},"{STATUS["ok"]}"'
        waiting = [
            Formula(f'=SUMIFS({area["gross"]},{area["cur"]},A{k},{area["status"]},"{STATUS[s]}")')
            for s in ("review", "exception")
        ]
        table.append([
            cur, Formula(f"=COUNTIFS({area['cur']},A{k})"), Formula(f"=SUMIFS({area['net']},{test})"), Formula(f"=SUMIFS({area['tax']},{test})"),
            Formula(f"=SUMIFS({area['gross']},{test})"), *waiting,
        ])  # fmt: skip
        mine = [i for i in invoices if (i.currency or "Unknown") == cur]
        good, review, held = ([i for i in mine if i.status == s] for s in ("ok", "review", "exception"))
        expected |= {f"Summary!B{k}": len(mine), f"Summary!C{k}": _total(good, "net_amount"), f"Summary!D{k}": _total(good, "tax_amount"),
                     f"Summary!E{k}": _total(good, "gross_amount"), f"Summary!F{k}": _total(review, "gross_amount"),
                     f"Summary!G{k}": _total(held, "gross_amount")}  # fmt: skip
    excel.write_table(summary, pd.DataFrame(table, columns=header, dtype=object), top=top, formats={"Invoices": "0"})
    for ws in (summary, register, items, issues):
        excel.autosize(ws)
        ws.freeze_panes = f"A{top + 1}" if ws is summary else "A2"
    excel.save_new(wb, path)
    return expected


def _total(items: list[Invoice], name: str) -> float:
    return round(sum(_amount(i, name) or 0.0 for i in items), 2)


def _day(text: str) -> Any:
    try:
        return date.fromisoformat(text)
    except ValueError:
        return text or None


def invoice_report(invoices: list[Invoice], chart_dir: Path, *, source: str = "") -> Report:
    r = Report(
        title="Invoice review",
        subtitle=f"{len(invoices)} invoices{f' from {source}' if source else ''}, {date.today():%d %B %Y}",
    )
    held = [i for i in invoices if i.status == "exception"]
    review = [i for i in invoices if i.status == "review"]
    good = [i for i in invoices if i.status == "ok"]
    by_currency: dict[str, float] = {}
    for i in invoices:
        if i.status == "ok" and i.gross_amount is not None:
            by_currency[i.currency or "GBP"] = by_currency.get(i.currency or "GBP", 0) + float(i.gross_amount)
    r.metrics([("Checked", str(len(good))), ("To review", str(len(review))), ("Exceptions", str(len(held))),
               *[(f"Payable, {c}", money(v, c)) for c, v in sorted(by_currency.items())][:2]])  # fmt: skip
    if held or review:
        r.heading("What needs attention")
        rows: list[list[Any]] = [["Supplier", "Invoice", "Status", "What was found"]]
        for i in [*held, *review]:
            rows.append(
                [
                    i.supplier or "Not found",
                    i.invoice_number or i.source_document,
                    STATUS[i.status],
                    "; ".join(x.message for x in i.issues),
                ]
            )
        r.table(rows)
    else:
        r.paragraph("Every invoice passed its checks.")
    main = max(by_currency, key=lambda c: by_currency[c], default="GBP")
    totals: dict[str, float] = {}
    for i in invoices:
        if i.status == "ok" and (i.currency or "GBP") == main and i.gross_amount is not None:
            totals[i.supplier or "Unknown"] = totals.get(i.supplier or "Unknown", 0) + float(i.gross_amount)
    if len(totals) > 1:
        ranked = sorted(totals.items(), key=lambda kv: -kv[1])[:10]
        chart = charts.bar_chart(chart_dir / "suppliers.png", f"Payable by supplier, {main}", [k for k, _ in ranked], [v for _, v in ranked], prefix=SYMBOLS.get(main, ""))  # fmt: skip
        r.heading("Payable by supplier").image(str(chart))
    r.heading("All invoices")
    r.table([["Supplier", "Invoice", "Date", "Due", "Gross", "Status"]] + [
        [i.supplier, i.invoice_number, i.invoice_date, i.due_date, money(_amount(i, "gross_amount"), i.currency or "GBP"), STATUS[i.status]] for i in invoices
    ])  # fmt: skip
    r.heading("How the checks work")
    r.paragraph("Net plus tax must equal the gross amount, line items must add up to the net amount, dates must be in order, and "
                "each supplier and invoice number may appear once. Only invoices that pass every check are counted as payable.")  # fmt: skip
    return r


# --- performance ---------------------------------------------------------------------------------


@dataclass
class Performance:
    frame: pd.DataFrame
    period: str | None
    groups: list[str]
    actual: str
    target: str | None
    units: str | None
    currency: str
    totals: dict[str, float]
    by_period: pd.DataFrame | None
    by_group: dict[str, pd.DataFrame]


_ACTUAL = ("revenue", "sales", "net sales", "sales value", "turnover", "income", "amount", "value")
_TARGET = ("target", "budget", "plan", "forecast", "sales target")
_UNITS = ("units", "quantity", "qty", "units sold", "volume")


def _column(frame: pd.DataFrame, names: tuple[str, ...]) -> str | None:
    lower = {str(c).lower(): str(c) for c in frame.columns}
    return next((lower[n] for n in names if n in lower), None)


def analyse(frame: pd.DataFrame, *, actual: str | None = None, target: str | None = None, currency: str = "GBP", source: str = "Source") -> Performance:  # fmt: skip
    """Work out what each column is and calculate performance. Columns can be named when guessing is not wanted."""
    numbers = [str(c) for c in frame.select_dtypes("number").columns]
    actual = actual or _column(frame[numbers], _ACTUAL) or (numbers[-1] if numbers else None)
    if actual is None or actual not in numbers:
        raise ValidationFailed("no column of figures to report on was found", columns=[str(c) for c in frame.columns])
    target = target or _column(frame[numbers], _TARGET)
    units = _column(frame[numbers], _UNITS)
    period = next((str(c) for c in frame.columns if c not in numbers and _is_dates(frame[c])), None)
    others = [str(c) for c in frame.columns if str(c) not in {*numbers, period, source}]
    groups = [c for c in others if 1 < frame[c].nunique() <= 20]
    measures = [m for m in (units, actual, target) if m]

    def table(key: Any) -> pd.DataFrame:
        t = frame.groupby(key, sort=True, observed=True)[measures].sum().reset_index()
        if target:
            t["Difference"] = t[actual] - t[target]
            t["Achieved"] = t[actual] / t[target].where(t[target] != 0)
        return t

    by_period = None
    if period:
        months = pd.to_datetime(frame[period]).dt.to_period("M").dt.to_timestamp()
        by_period = table(months.rename(period))
    totals = {m: round(float(frame[m].sum()), 2) for m in measures}
    return Performance(
        frame, period, groups, actual, target, units, currency, totals, by_period,
        {g: table(g).sort_values(actual, ascending=False, ignore_index=True) for g in groups},
    )  # fmt: skip


def _is_dates(column: Any) -> bool:
    values = column.dropna()
    return len(values) > 0 and all(isinstance(v, date | datetime | pd.Timestamp) for v in values)


def performance_workbook(p: Performance, path: Path) -> dict[str, float]:
    """Data, live summary formulas and charts. Returns expected values for independent verification."""
    wb, summary = excel.new_workbook("Summary")
    data = wb.create_sheet("Data")
    excel.write_table(data, p.frame, name="Data", totals=list(p.totals))
    n = len(p.frame)
    letters = {str(c): excel.get_column_letter(i + 1) for i, c in enumerate(p.frame.columns)}
    excel.set_cell(summary["A1"], "Performance summary")
    summary["A1"].font = excel.Font(name=excel.FONT, bold=True, size=14)
    excel.set_cell(summary["A2"], "All figures are formulas over the Data sheet.")
    expected = {f"Data!{letters[m]}{n + 2}": v for m, v in p.totals.items()}
    row = 4
    anchor = 4
    for g, t in p.by_group.items():
        measures = [m for m in (p.units, p.actual, p.target) if m]
        header = [g, *measures] + (["Difference", "Achieved"] if p.target else [])
        rows = []
        for k, name in enumerate(t[g], start=row + 1):
            cells: list[Any] = [name]
            for m in measures:
                rng = lambda col: f"Data!${letters[col]}$2:${letters[col]}${n + 1}"  # noqa: E731
                cells.append(Formula(f"=SUMIFS({rng(m)},{rng(g)},$A{k})"))
                expected[f"Summary!{excel.get_column_letter(len(cells))}{k}"] = round(float(t.loc[k - row - 1, m]), 2)
            if p.target:
                a, b = excel.get_column_letter(len(cells) - 1), excel.get_column_letter(len(cells))
                cells += [Formula(f"={a}{k}-{b}{k}"), Formula(f"=IF({b}{k}=0,0,{a}{k}/{b}{k})")]
            rows.append(cells)
        excel.write_table(summary, pd.DataFrame(rows, columns=header, dtype=object), top=row, formats={"Achieved": "0.0%", **({p.units: "#,##0"} if p.units else {})})  # fmt: skip
        cols = [header.index(m) + 1 for m in (p.actual, p.target) if m]
        excel.add_chart(summary, kind="bar", title=f"{p.actual} by {g.lower()}", top=row, categories_col=1, value_cols=cols, rows=len(t), anchor=f"I{anchor}")  # fmt: skip
        row += len(t) + 3
        anchor += 19
    for ws in (summary, data):
        excel.autosize(ws)
    data.freeze_panes = "A2"
    excel.save_new(wb, path)
    return expected


def performance_report(p: Performance, chart_dir: Path, *, title: str, sources: list[str]) -> Report:
    """An executive summary: headline figures, what moved, and the tables behind them. Every sentence is computed."""
    sym = SYMBOLS.get(p.currency, "")
    actual, target = p.totals[p.actual], p.totals.get(p.target or "")
    r = Report(title=title, subtitle=f"Prepared {date.today():%d %B %Y} from {len(sources)} workbooks")
    cards = [(p.actual, f"{sym}{charts.compact(actual)}")]
    if target:
        cards += [(p.target or "Target", f"{sym}{charts.compact(target)}"), ("Achieved", f"{actual / target:.1%}")]
    if p.units:
        cards.append((p.units, f"{p.totals[p.units]:,.0f}"))
    r.metrics(cards)
    r.heading("Summary")
    points = []
    if target:
        gap = actual - target
        points.append(f"{p.actual} was {sym}{actual:,.0f} against a {(p.target or 'target').lower()} of {sym}{target:,.0f}: {abs(gap) / target:.1%} {'above' if gap >= 0 else 'below'}.")  # fmt: skip
    for g, t in p.by_group.items():
        best = t.iloc[0]
        line = f"{best[g]} was the largest {g.lower()} with {sym}{best[p.actual]:,.0f}, {best[p.actual] / actual:.0%} of the total."
        if p.target:
            weak = t.sort_values("Achieved").iloc[0]
            if weak["Achieved"] < 1:
                who = "It was also" if weak[g] == best[g] else f"{weak[g]} was"
                line += f" {who} furthest behind, at {weak['Achieved']:.1%} of {(p.target or 'target').lower()}."
        points.append(line)
    if p.by_period is not None and len(p.by_period) > 1:
        first, last = p.by_period.iloc[0], p.by_period.iloc[-1]
        change = last[p.actual] / first[p.actual] - 1 if first[p.actual] else 0
        top = p.by_period.loc[p.by_period[p.actual].idxmax()]
        points.append(f"{p.actual} {'rose' if change >= 0 else 'fell'} {abs(change):.1%} from {first[p.period]:%B} to {last[p.period]:%B %Y}. The strongest month was {top[p.period]:%B}.")  # fmt: skip
    r.bullets(points)
    if p.by_period is not None and len(p.by_period) > 2:
        series = {p.actual: p.by_period[p.actual].tolist()} | (
            {p.target: p.by_period[p.target].tolist()} if p.target else {}
        )
        img = charts.line_chart(
            chart_dir / "trend.png",
            f"{p.actual} by month",
            [f"{d:%b}" for d in p.by_period[p.period]],
            series,
            prefix=sym,
        )
        r.heading("Trend").image(str(img))
    for i, (g, t) in enumerate(p.by_group.items()):
        r.heading(f"By {g.lower()}")
        names = [str(x) for x in t[g]]
        series = {p.actual: t[p.actual].tolist()} | ({p.target: t[p.target].tolist()} if p.target else {})
        img = charts.grouped_bars(chart_dir / f"group-{i}.png", f"{p.actual} by {g.lower()}", names, series, prefix=sym)
        r.image(str(img))
        header = [g, p.actual] + ([p.target, "Difference", "Achieved"] if p.target else [])
        rows = [[x[g], money(x[p.actual], p.currency)] + ([money(x[p.target], p.currency), money(x["Difference"], p.currency), f"{x['Achieved']:.1%}"] if p.target else []) for _, x in t.iterrows()]  # fmt: skip
        r.table([header, *rows])
    r.heading("Sources")
    r.bullets(sources)
    return r
