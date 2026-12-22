"""Reads approved sources into records of known facts, each with its origin."""

from __future__ import annotations

import csv
from pathlib import Path
from typing import Any

from ..core.errors import ValidationFailed
from ..documents.extraction import load_document
from ..documents.provenance import Provenance
from ..security.isolation import sha256_file
from .adapt import plain
from .ontology import concept_of
from .schemas import SourceRecord, SourceValue


def record_from_dict(
    data: dict[str, Any], *, name: str = "", method: Any = "record", document: str = ""
) -> SourceRecord:
    out: list[SourceValue] = []

    def walk(value: Any, path: list[str]) -> None:
        if isinstance(value, dict):
            for k, v in value.items():
                walk(v, [*path, str(k)])
        elif value not in (None, "") and not isinstance(value, list):
            out.append(
                SourceValue(
                    key=" ".join(path),
                    value=value,
                    source=Provenance(document=document, method=method, cell=".".join(path)),
                )
            )

    walk(data, [])
    return SourceRecord(name=name or _subject(out) or document or "record", values=out)


def _subject(values: list[SourceValue]) -> str:
    for wanted in ("company_name", "full_name", "contact_name"):
        for v in values:
            if concept_of(v.key)[0] == wanted:
                return plain(v.value)
    return ""


def _is_label(value: Any) -> bool:
    return isinstance(value, str) and 1 < len(value.strip()) < 80


def _from_rows(rows: list[list[tuple[Any, str]]], document: str, sha: str, sheet: str) -> list[SourceRecord]:
    """``rows`` holds (value, cell reference). Handles label/value lists and one-record-per-row tables."""
    rows = [r for r in rows if any(v not in (None, "") for v, _ in r)]
    if not rows:
        return []
    header = [v for v, _ in rows[0]]
    named = [h for h in header if _is_label(h)]
    recognised = sum(concept_of(str(h))[1] >= 0.8 for h in named)
    first_column = [r[0][0] for r in rows if r and _is_label(r[0][0])]
    column_recognised = sum(concept_of(v)[1] >= 0.8 for v in first_column)
    is_table = len(named) >= 2 and len(rows) >= 2 and recognised >= max(2, column_recognised)

    def make(key: str, value: Any, ref: str, row: int) -> SourceValue:
        source = Provenance(document=document, sha256=sha, method="cell", sheet=sheet or None, cell=ref, row=row)
        return SourceValue(key=key, value=value, source=source)

    if is_table:
        records = []
        for n, row in enumerate(rows[1:], start=2):
            values = [
                make(str(header[i]).strip(), v, ref, n)
                for i, (v, ref) in enumerate(row)
                if i < len(header) and _is_label(header[i]) and v not in (None, "")
            ]
            if values:
                records.append(SourceRecord(name=_subject(values) or f"{sheet or document} row {n}", values=values))
        return records
    values = []
    for n, row in enumerate(rows, start=1):
        cells = [(v, ref) for v, ref in row if v not in (None, "")]
        if len(cells) >= 2 and _is_label(cells[0][0]):
            values.append(make(str(cells[0][0]).strip(), cells[1][0], cells[1][1], n))
    return [SourceRecord(name=_subject(values) or sheet or document, values=values)] if values else []


def load_source(path: Path) -> list[SourceRecord]:
    """Records held in a file. A label/value sheet gives one record; a table gives one per row."""
    suffix = path.suffix.lower()
    sha = sha256_file(path)
    if suffix in (".xlsx", ".xlsm"):
        from openpyxl import load_workbook

        wb = load_workbook(path, data_only=True)
        tables: list[SourceRecord] = []
        for ws in wb.worksheets:
            if ws.sheet_state != "visible":
                continue
            rows = [[(c.value, c.coordinate) for c in row] for row in ws.iter_rows()]
            tables.extend(_from_rows(rows, path.name, sha, ws.title))
        if len(tables) > 1 and not any(_tabular(t) for t in tables):
            # Several label/value sheets describe one subject (company details, bank details, contacts).
            merged = [v for t in tables for v in t.values]
            return [SourceRecord(name=_subject(merged) or path.stem, values=merged)]
        return tables
    if suffix in (".csv", ".tsv"):
        with path.open(encoding="utf-8-sig", newline="") as fh:
            grid = list(csv.reader(fh, delimiter="\t" if suffix == ".tsv" else ","))
        return _from_rows(
            [[(v.strip(), f"R{r}C{c}") for c, v in enumerate(row, 1)] for r, row in enumerate(grid, 1)],
            path.name,
            sha,
            "",
        )
    if suffix == ".json":
        import json

        data = json.loads(path.read_text(encoding="utf-8"))
        items = data if isinstance(data, list) else [data]
        return [record_from_dict(i, document=path.name) for i in items if isinstance(i, dict)]
    doc = load_document(path)
    values = []
    for line in doc.lines:
        cells = [c.text.strip() for c in line.cells]
        pairs = []
        if len(cells) >= 2 and _is_label(cells[0]):
            pairs.append((cells[0].rstrip(":"), cells[1]))
        elif ":" in cells[0]:
            key, _, value = cells[0].partition(":")
            pairs.append((key, value))
        for key, value in pairs:
            if value.strip() and len(key.split()) <= 8 and concept_of(key)[1] >= 0.7:
                values.append(
                    SourceValue(key=key.strip(), value=value.strip(), source=doc.provenance(line, line.cells[0]))
                )
    if not values:
        raise ValidationFailed(f"no labelled information was found in {path.name}")
    return [SourceRecord(name=_subject(values) or path.stem, values=values)]


def _tabular(record: SourceRecord) -> bool:
    """True when the record came from one row of a table rather than a label/value list."""
    rows = {v.source.row for v in record.values}
    return len(rows) == 1 and len(record.values) > 1


def merge_records(records: list[SourceRecord]) -> SourceRecord:
    """Combine what several sources say about one subject. Disagreements surface later as conflicts."""
    values = [v for r in records for v in r.values]
    return SourceRecord(name=next((r.name for r in records if r.name), "record"), values=values)
