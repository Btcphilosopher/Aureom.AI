"""Supported project-format migrations.

Format 1 (the milestone-1 development layout) stored everything in a single
``project.json``: rotations as XYZ Euler **radians** (``rotation_euler``), an
integer frame rate (``fps``), the active camera as ``scene.active_camera`` and
mesh data inline under ``meshes``. Format 2 is the current multi-file,
generation-based bundle (see store.py).

``migrate`` converts in memory; the original files are left untouched until
the user saves, which writes format 2 alongside them.
"""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path

from ..core.ids import is_valid_id


class MigrationError(Exception):
    pass


def _deg(v):
    return [math.degrees(float(a)) for a in v]


def migrate_v1(data: dict) -> tuple[dict, dict]:
    """Return (parts, meshes) in format-2 shape from a format-1 project.json."""
    if data.get("format_version") != 1:
        raise MigrationError("not a format-1 project")
    sc = copy.deepcopy(data.get("scene") or {})
    objects = {}
    for oid, o in (sc.get("objects") or {}).items():
        o = dict(o)
        t = dict(o.get("transform") or {})
        if "rotation_euler" in t:
            t["rotation"] = _deg(t.pop("rotation_euler"))
        t.setdefault("rotation", [0.0, 0.0, 0.0])
        o["transform"] = t
        o.setdefault("collection_ids", [o.pop("collection_id")] if o.get("collection_id") else [])
        o.pop("collection_id", None)
        objects[oid] = o
    anim = data.get("animation") or {}
    tracks = {}
    for tid, tr in (anim.get("tracks") or {}).items():
        tr = copy.deepcopy(tr)
        if tr.get("property") == "transform.rotation_euler":
            tr["property"] = "transform.rotation"
            for k in tr.get("keys", []):
                k["value"] = _deg(k["value"])
        tracks[tid] = tr
    fps = anim.get("fps", 24)
    if isinstance(fps, float) and not fps.is_integer():
        known = {23.976: (24000, 1001), 29.97: (30000, 1001), 59.94: (60000, 1001)}
        num, den = known.get(round(fps, 3), (round(fps * 1000), 1000))
    else:
        num, den = int(fps), 1
    timeline = {"frame_start": int(anim.get("frame_start", 1)), "frame_end": int(anim.get("frame_end", 96)),
                "fps_num": num, "fps_den": den, "loop": bool(anim.get("loop", True))}
    cam = sc.get("active_camera")
    if cam is not None and not is_valid_id(cam, "object"):
        cam = None
    world = sc.get("world") or {}
    parts = {
        "scene": {"schema": "aureom.scene/2", "project_id": data["project_id"], "name": data.get("name", "Untitled"),
                  "revision": int(data.get("revision", 0)), "objects": objects,
                  "collections": sc.get("collections") or {}, "materials": sc.get("materials") or {},
                  "viewpoints": {}, "generators": {},
                  "settings": {"scene": {"active_camera_id": cam},
                               "world": {"mode": world.get("mode", "color"), "color": world.get("color", [0.05, 0.05, 0.055]),
                                         "strength": world.get("strength", 1.0),
                                         "environment_asset_id": world.get("environment_asset_id")}}},
        "animation": {"schema": "aureom.animation/1", "timeline": timeline, "tracks": tracks},
        "render": {"schema": "aureom.render/1", "render": data.get("render") or {
            "resolution_x": 1920, "resolution_y": 1080, "final_samples": 128, "still_format": "PNG"}},
        "assets": {"schema": "aureom.assets/1", "assets": data.get("assets") or {}},
    }
    return parts, dict(data.get("meshes") or {})


def migrate(path: Path, manifest: dict):
    version = manifest.get("format_version")
    if version == 1:
        parts, meshes = migrate_v1(manifest)
        new_manifest = {"format": "aureom.cgi.project", "format_version": 2, "project_id": manifest["project_id"],
                        "name": manifest.get("name", "Untitled"), "generation": 0, "data_dir": "data/gen-000000",
                        "files": {}, "checksums": {}, "migrated_from": 1}
        from .store import validate_schema
        for name, d in parts.items():
            validate_schema(name, d, f"migrated {name}")
        return new_manifest, parts, meshes
    raise MigrationError(f"no migration from project format {version}")


def read_legacy(path: Path) -> dict | None:
    p = Path(path) / "project.json"
    if p.exists():
        return json.loads(p.read_text("utf-8"))
    return None
