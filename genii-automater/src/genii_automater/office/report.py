"""A format-neutral report, rendered to Word, PDF or PowerPoint from the same content."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class Block(BaseModel):
    kind: Literal["heading", "paragraph", "bullets", "table", "image", "metrics", "page_break"]
    text: str = ""
    level: int = 1
    items: list[str] = Field(default_factory=list)
    rows: list[list[Any]] = Field(default_factory=list)
    caption: str = ""
    path: str = ""
    #: [(label, value)] for a row of headline figures.
    metrics: list[tuple[str, str]] = Field(default_factory=list)


class Report(BaseModel):
    title: str
    subtitle: str = ""
    author: str = "GENII AUTOMATER"
    blocks: list[Block] = Field(default_factory=list)

    def heading(self, text: str, level: int = 1) -> Report:
        self.blocks.append(Block(kind="heading", text=text, level=level))
        return self

    def paragraph(self, text: str) -> Report:
        self.blocks.append(Block(kind="paragraph", text=text))
        return self

    def bullets(self, items: list[str]) -> Report:
        self.blocks.append(Block(kind="bullets", items=items))
        return self

    def table(self, rows: list[list[Any]], caption: str = "") -> Report:
        self.blocks.append(Block(kind="table", rows=rows, caption=caption))
        return self

    def image(self, path: str, caption: str = "") -> Report:
        self.blocks.append(Block(kind="image", path=path, caption=caption))
        return self

    def metrics(self, pairs: list[tuple[str, str]]) -> Report:
        self.blocks.append(Block(kind="metrics", metrics=pairs))
        return self


def cell_text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:,.2f}"
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, int):
        return f"{value:,}"
    return str(value)


def is_numeric(value: Any) -> bool:
    if isinstance(value, bool):
        return False
    if isinstance(value, int | float):
        return True
    return (
        isinstance(value, str)
        and bool(value)
        and value.strip("£€$-+%.,()0123456789KMB ") == ""
        and any(c.isdigit() for c in value)
    )
