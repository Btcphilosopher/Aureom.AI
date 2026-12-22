"""Rebuilds lines and columns from positioned words, for text PDFs and OCR output alike."""

from __future__ import annotations

from dataclasses import dataclass, field
from itertools import pairwise


@dataclass(frozen=True)
class Word:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    page: int = 1
    confidence: float = 1.0

    @property
    def height(self) -> float:
        return self.y1 - self.y0


@dataclass
class Cell:
    """A run of words separated from its neighbours by a wide gap."""

    words: list[Word]

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float:
        return self.words[0].x0

    @property
    def x1(self) -> float:
        return self.words[-1].x1

    @property
    def bbox(self) -> list[float]:
        return [
            round(v, 1)
            for v in (
                self.x0,
                min(w.y0 for w in self.words),
                self.x1,
                max(w.y1 for w in self.words),
            )
        ]

    @property
    def confidence(self) -> float:
        return min(w.confidence for w in self.words)


@dataclass
class Line:
    cells: list[Cell]
    page: int
    index: int = 0
    height: float = field(default=0.0)

    @property
    def text(self) -> str:
        return "  ".join(c.text for c in self.cells)

    @property
    def y0(self) -> float:
        return min(c.bbox[1] for c in self.cells)

    @property
    def y1(self) -> float:
        return max(c.bbox[3] for c in self.cells)


def build_lines(words: list[Word], *, gap_factor: float = 1.1) -> list[Line]:
    lines: list[Line] = []
    for page in sorted({w.page for w in words}):
        rows: list[list[Word]] = []
        for word in sorted((w for w in words if w.page == page), key=lambda w: ((w.y0 + w.y1) / 2, w.x0)):
            middle = (word.y0 + word.y1) / 2
            for row in reversed(rows[-3:]):
                ref = row[0]
                if abs((ref.y0 + ref.y1) / 2 - middle) < 0.45 * max(ref.height, word.height, 1):
                    row.append(word)
                    break
            else:
                rows.append([word])
        for row in rows:
            row.sort(key=lambda w: w.x0)
            height = sorted(w.height for w in row)[len(row) // 2]
            cells = [Cell([row[0]])]
            for prev, word in pairwise(row):
                if word.x0 - prev.x1 > gap_factor * max(height, 4):
                    cells.append(Cell([word]))
                else:
                    cells[-1].words.append(word)
            lines.append(Line(cells=cells, page=page, height=height))
    for i, line in enumerate(lines):
        line.index = i
    return lines
