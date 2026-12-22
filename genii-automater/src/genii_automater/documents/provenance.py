"""Where a value came from. Every extracted or mapped value carries one of these."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field

Method = Literal["text", "table", "ocr", "form_field", "cell", "record", "user", "llm", "derived", "memory"]


class Provenance(BaseModel):
    document: str = ""
    sha256: str | None = None
    method: Method = "text"
    page: int | None = None
    sheet: str | None = None
    cell: str | None = None
    row: int | None = None
    bbox: list[float] | None = None
    excerpt: str | None = None

    def describe(self) -> str:
        parts = [self.document or self.method]
        if self.sheet:
            parts.append(f"{self.sheet}!{self.cell}" if self.cell else self.sheet)
        if self.page:
            parts.append(f"page {self.page}")
        if self.method in ("ocr", "llm", "derived", "user", "memory"):
            parts.append({"user": "provided by user", "memory": "approved mapping"}.get(self.method, self.method))
        return ", ".join(p for p in parts if p)


class Extracted(BaseModel):
    """A value with its confidence and origin. ``value`` is None when nothing reliable was found."""

    value: Any = None
    confidence: float = 0.0
    source: Provenance = Field(default_factory=Provenance)
    note: str | None = None
