"""Immutable engine snapshots of the document.

A snapshot is the document dict plus resolved absolute asset paths and their
status. Snapshots are deep copies, so later edits never affect a running job.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from ..core.scene import Document


def resolve_asset_path(path: str, project_root: Path | None) -> Path | None:
    if not path:
        return None
    p = Path(path)
    if p.is_absolute():
        return p
    return (project_root / p) if project_root else None


def engine_scene(doc: Document, project_root: Path | None) -> dict:
    d = doc.to_dict()
    for a in d["assets"].values():
        abs_path = resolve_asset_path(a["path"], project_root)
        a["abs_path"] = str(abs_path) if abs_path else None
        a["status"] = "ok" if abs_path is not None and abs_path.is_file() else "missing"
    return d


def write_snapshot(scene: dict, path: Path) -> Path:
    """Write a snapshot atomically and make it read-only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(scene, separators=(",", ":")), "utf-8")
    os.replace(tmp, path)
    try:
        os.chmod(path, 0o444)
    except OSError:
        pass
    return path
