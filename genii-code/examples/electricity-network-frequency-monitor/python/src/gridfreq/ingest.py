"""CSV ingestion with an account of every row that was not used."""

from __future__ import annotations

import csv
import io
from collections.abc import Iterable
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import numpy as np

from gridfreq.series import NS, FrequencySeries
from gridfreq.settings import Thresholds

TIME_COLUMNS = ("timestamp", "time", "datetime", "date_time", "utc", "dtm", "t")
VALUE_COLUMNS = ("frequency", "frequency_hz", "freq", "freq_hz", "hz", "f", "value")
MAX_REPORTED = 20


class IngestError(ValueError):
    """The file as a whole cannot be used."""


@dataclass
class IngestReport:
    source: str
    rows: int = 0
    accepted: int = 0
    malformed: int = 0
    implausible: int = 0
    duplicates: int = 0
    out_of_order: int = 0
    rate: float = 0.0
    missing_samples: int = 0
    #: The first problems found, as {"line", "reason", "text"}.
    problems: list[dict] = field(default_factory=list)

    def note(self, line: int, reason: str, text: str) -> None:
        if len(self.problems) < MAX_REPORTED:
            self.problems.append({"line": line, "reason": reason, "text": text[:120]})

    def as_dict(self) -> dict:
        return asdict(self)


def parse_time(text: str) -> int:
    """Nanoseconds since 1970 from ISO 8601 or a number in seconds, milliseconds, microseconds or nanoseconds.

    A time without an offset is taken as UTC.
    """
    text = text.strip()
    try:
        number = float(text)
    except ValueError:
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=UTC)
        return int(moment.replace(microsecond=0).timestamp()) * NS + moment.microsecond * 1000
    if not np.isfinite(number):
        raise ValueError("not a finite time")
    magnitude = abs(number)
    unit = NS if magnitude < 1e11 else 1_000_000 if magnitude < 1e14 else 1000 if magnitude < 1e17 else 1
    return int(text) * unit if text.lstrip("+-").isdigit() else round(number * unit)


def read_csv(source: str | Path | io.TextIOBase, *, rate: float | None = None, thresholds: Thresholds | None = None) -> tuple[FrequencySeries, IngestReport]:
    """Read time-stamped frequency readings. Columns are found by name, or by position without a header."""
    if isinstance(source, str | Path):
        with open(source, newline="", encoding="utf-8-sig") as handle:
            return _read(handle, str(source), rate, thresholds or Thresholds())
    return _read(source, "stream", rate, thresholds or Thresholds())


def _read(handle: Iterable[str], name: str, rate: float | None, thresholds: Thresholds) -> tuple[FrequencySeries, IngestReport]:
    report = IngestReport(source=name)
    lines = iter(handle)
    first = next(lines, None)
    if first is None or not first.strip():
        raise IngestError("The file is empty.")
    delimiter = max(",;\t|", key=first.count)
    header = [cell.strip().lower().replace(" ", "_") for cell in next(csv.reader([first], delimiter=delimiter))]
    if len(header) < 2:
        raise IngestError("At least two columns are needed: time and frequency.")
    time_column = next((header.index(c) for c in TIME_COLUMNS if c in header), None)
    value_column = next((header.index(c) for c in VALUE_COLUMNS if c in header), None)
    pending: list[str] = []
    if time_column is None or value_column is None:
        try:
            parse_time(header[0])
            float(header[1])
        except ValueError as exc:
            raise IngestError(f"No time and frequency columns found. Columns: {', '.join(header)}.") from exc
        time_column, value_column, pending = 0, 1, [first]

    low, high = thresholds.nominal * (1 - thresholds.plausible), thresholds.nominal * (1 + thresholds.plausible)
    times: list[int] = []
    values: list[float] = []
    first_line = 1 if pending else 2

    def rows() -> Iterable[str]:
        yield from pending
        yield from lines

    # Decimal commas are common where ";" separates the columns.
    decimal_comma = delimiter != ","
    for number, row in enumerate(csv.reader(rows(), delimiter=delimiter), first_line):
        if not row or not any(cell.strip() for cell in row):
            continue
        report.rows += 1
        try:
            time_ns = parse_time(row[time_column])
            text = row[value_column].strip()
            value = float(text.replace(",", ".") if decimal_comma else text)
        except (ValueError, IndexError, OverflowError) as exc:
            report.malformed += 1
            report.note(number, f"malformed: {exc}", delimiter.join(row))
            continue
        if not low <= value <= high:
            report.implausible += 1
            report.note(number, f"implausible: outside {low:g} to {high:g} Hz", delimiter.join(row))
            continue
        times.append(time_ns)
        values.append(value)
    if len(times) < 2:
        raise IngestError(f"Only {len(times)} of {report.rows} rows could be used.")
    stamps = np.array(times, dtype=np.int64)
    steps = np.diff(stamps)
    report.accepted = len(times)
    report.out_of_order = int(np.sum(steps < 0))
    report.duplicates = len(stamps) - len(np.unique(stamps))
    try:
        series = FrequencySeries.from_samples(stamps, np.array(values), rate)
    except ValueError as exc:
        raise IngestError(str(exc)) from exc
    report.rate = series.rate
    report.missing_samples = int(np.sum(np.isnan(series.values)))
    return series, report


def write_csv(series: FrequencySeries, target: str | Path) -> None:
    from gridfreq.series import iso

    with open(target, "w", newline="", encoding="utf-8") as handle:
        writer = csv.writer(handle)
        writer.writerow(("timestamp", "frequency_hz"))
        for index, value in enumerate(series.values):
            if np.isfinite(value):
                writer.writerow((iso(series.time_ns(index)), f"{value:.4f}"))
