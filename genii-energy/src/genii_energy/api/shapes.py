"""How stored rows look in answers."""

from __future__ import annotations

from typing import Any

from genii_energy.db import tables as t
from genii_energy.security.roles import MEANING


def row(x: Any, *leave_out: str) -> dict[str, Any]:
    """Every column but the owner and what is named."""
    return {c.name: getattr(x, c.name) for c in x.__table__.columns if c.name not in ("organisation_id", *leave_out)}


def model(x: t.EnergyModel) -> dict[str, Any]:
    return row(x)


def version(x: t.ModelVersion, document: bool = False) -> dict[str, Any]:
    return {**row(x, *(() if document else ("document",)), "operations"), "operation_count": len(x.operations), "meaning": MEANING[x.maturity]}


def run(x: t.StudyRun, full: bool = False) -> dict[str, Any]:
    return row(x, *(() if full else ("result",)))


def message(x: t.ChatMessage) -> dict[str, Any]:
    """A turn. Its details are complete or absent; while it runs, `stage` says how far it is."""
    return {**row(x), "detail": x.detail if "intent" in (x.detail or {}) else None}


def report(x: t.Report) -> dict[str, Any]:
    return {**row(x, "html", "pdf"), "has_html": x.html is not None, "has_pdf": x.pdf is not None}


def document(x: t.Document) -> dict[str, Any]:
    return row(x, "content")
