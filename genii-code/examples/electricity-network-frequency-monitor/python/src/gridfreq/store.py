"""History of readings in SQLite."""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path

import numpy as np

from gridfreq.series import FrequencySeries


class HistoryStore:
    """Readings keyed by time. Storing the same period twice replaces it, so imports can be repeated."""

    def __init__(self, path: str | Path = ":memory:") -> None:
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._lock = threading.Lock()
        with self._lock, self._db:
            self._db.execute("PRAGMA journal_mode = WAL")
            self._db.execute("CREATE TABLE IF NOT EXISTS reading (time_ns INTEGER PRIMARY KEY, hz REAL NOT NULL) WITHOUT ROWID")

    def close(self) -> None:
        self._db.close()

    def append(self, series: FrequencySeries) -> int:
        rows = [(series.time_ns(i), float(v)) for i, v in enumerate(series.values) if np.isfinite(v)]
        return self.append_readings(rows)

    def append_readings(self, rows: list[tuple[int, float]]) -> int:
        with self._lock, self._db:
            self._db.executemany("INSERT OR REPLACE INTO reading (time_ns, hz) VALUES (?, ?)", rows)
        return len(rows)

    def extent(self) -> tuple[int, int, int] | None:
        """First time, last time and number of readings, or None when the history is empty."""
        with self._lock:
            first, last, count = self._db.execute("SELECT min(time_ns), max(time_ns), count(*) FROM reading").fetchone()
        return (first, last, count) if count else None

    def load(self, start_ns: int | None = None, end_ns: int | None = None) -> FrequencySeries:
        with self._lock:
            rows = self._db.execute(
                "SELECT time_ns, hz FROM reading WHERE time_ns >= ? AND time_ns < ? ORDER BY time_ns",
                (start_ns if start_ns is not None else -(2**63), end_ns if end_ns is not None else 2**63 - 1),
            ).fetchall()
        if len(rows) < 2:
            raise LookupError("No readings in this period.")
        table = np.array(rows, dtype=object)
        return FrequencySeries.from_samples(table[:, 0].astype(np.int64), table[:, 1].astype(np.float64))
