"""``.aureomcgi`` project bundles: atomic save, validated load, migration.

Layout (documented in docs/PROJECT_FORMAT.md)::

    Name.aureomcgi/
      manifest.json                 commit point; names the current data generation
      data/gen-000007/              one complete, immutable generation of documents
        scene.json  animation.json  render.json  assets.json
      geometry/me_<hash>.json       content-addressed mesh data (immutable)
      assets/textures|environments|models|heightmaps/   copied asset files
      thumbnails/preview.png
      engine/snapshot.blend         optional engine-native snapshot (derived)
      renders/<job>/                render outputs and job manifests
      autosave/                     autosave bundle (same structure, no renders)
      cache/                        disposable

Atomicity: a save writes a *new* generation directory (each file written to a
temporary name, flushed, fsynced, renamed), then replaces ``manifest.json``
in one ``os.replace``. A crash at any point leaves either the old or the new
manifest — both point to complete generations. The last three generations are
kept; checksums in the manifest are verified on load and a damaged generation
falls back to the previous intact one.

Only JSON is read or written for project data; nothing is unpickled or
executed on load.
"""
from __future__ import annotations

import datetime as _dt
import hashlib
import json
import os
import shutil
from dataclasses import dataclass, field
from pathlib import Path

import jsonschema

from .. import __version__, APP_NAME
from ..core.primitives import blob_to_mesh, GeometryError
from ..core.scene import Document, SceneError
from . import migrations

FORMAT = "aureom.cgi.project"
FORMAT_VERSION = 2
EXTENSION = ".aureomcgi"
KEEP_GENERATIONS = 3
SCHEMA_DIR = Path(__file__).resolve().parent / "schemas"
_schemas: dict[str, dict] = {}


class ProjectError(Exception):
    pass


def schema(name: str) -> dict:
    if name not in _schemas:
        _schemas[name] = json.loads((SCHEMA_DIR / f"{name}.schema.json").read_text("utf-8"))
    return _schemas[name]


def validate_schema(name: str, data: dict, label: str | None = None) -> None:
    try:
        jsonschema.validate(data, schema(name))
    except jsonschema.ValidationError as e:
        where = "/".join(str(p) for p in e.absolute_path) or "(root)"
        raise ProjectError(f"{label or name}: schema violation at {where}: {e.message}") from None


def _utc() -> str:
    return _dt.datetime.now(_dt.timezone.utc).replace(microsecond=0).isoformat()


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def sha256_file(path: Path, chunk: int = 1 << 20) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _fsync_dir(d: Path):
    if os.name != "posix":
        return
    try:
        fd = os.open(str(d), os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    except OSError:
        pass


def atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f".{path.name}.tmp-{os.getpid()}")
    with open(tmp, "wb") as f:
        f.write(data)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    _fsync_dir(path.parent)


def _dump(obj) -> bytes:
    return (json.dumps(obj, indent=1, sort_keys=False, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")


def split_document(doc: Document) -> dict[str, dict]:
    d = doc.to_dict()
    scene = {"schema": d["schema"], "project_id": d["project_id"], "name": d["name"], "revision": d["revision"],
             "objects": d["objects"], "collections": d["collections"], "materials": d["materials"],
             "viewpoints": d["viewpoints"], "generators": d["generators"],
             "settings": {"scene": d["settings"]["scene"], "world": d["settings"]["world"]}}
    animation = {"schema": "aureom.animation/1", "timeline": d["settings"]["timeline"], "tracks": d["tracks"]}
    render = {"schema": "aureom.render/1", "render": d["settings"]["render"]}
    assets = {"schema": "aureom.assets/1", "assets": d["assets"]}
    return {"scene": scene, "animation": animation, "render": render, "assets": assets}


def join_document(parts: dict[str, dict], meshes: dict[str, dict]) -> Document:
    s = parts["scene"]
    data = {"schema": s["schema"], "project_id": s["project_id"], "name": s["name"], "revision": s.get("revision", 0),
            "objects": s["objects"], "collections": s["collections"], "materials": s["materials"],
            "viewpoints": s.get("viewpoints", {}), "generators": s.get("generators", {}),
            "tracks": parts["animation"]["tracks"], "assets": parts["assets"]["assets"], "meshes": meshes,
            "settings": {"scene": s["settings"]["scene"], "world": s["settings"]["world"],
                         "timeline": parts["animation"]["timeline"], "render": parts["render"]["render"]}}
    return Document.from_dict(data)


@dataclass
class LoadResult:
    document: Document
    path: Path
    manifest: dict
    warnings: list = field(default_factory=list)
    missing_assets: list = field(default_factory=list)
    missing_geometry: list = field(default_factory=list)
    migrated_from: int | None = None
    recovered_generation: int | None = None


def referenced_mesh_ids(doc: Document) -> set[str]:
    return {o.mesh.source["mesh_id"] for o in doc.objects.values() if o.mesh and o.mesh.source["kind"] == "mesh"}


def save_project(doc: Document, path: Path, thumbnail_png: bytes | None = None, engine_snapshot: dict | None = None,
                 fail_after: str | None = None) -> dict:
    """Save atomically. ``fail_after`` is a test hook that raises after the
    named step ('data', 'geometry') to simulate a crash mid-save."""
    path = Path(path)
    if path.suffix != EXTENSION:
        raise ProjectError(f"project folders must end in {EXTENSION}")
    parts = split_document(doc)
    for name, data in parts.items():
        validate_schema(name, data)
    path.mkdir(parents=True, exist_ok=True)
    for sub in ("data", "geometry", "assets", "thumbnails", "renders", "cache"):
        (path / sub).mkdir(exist_ok=True)

    old_manifest = read_manifest(path) if (path / "manifest.json").exists() else None
    if old_manifest and old_manifest.get("project_id") != doc.project_id:
        raise ProjectError("this folder contains a different project; choose another location")
    used = referenced_mesh_ids(doc)
    for mid in sorted(used):
        gp = path / "geometry" / f"{mid}.json"
        if not gp.exists():
            blob = doc.meshes.get(mid)
            if blob is None:
                raise ProjectError(f"mesh data {mid} is referenced but not loaded")
            atomic_write_bytes(gp, _dump(blob))
    if fail_after == "geometry":
        raise ProjectError("simulated crash after geometry")

    gen = (old_manifest or {}).get("generation", 0) + 1
    existing = sorted(int(p.name[4:]) for p in (path / "data").glob("gen-*") if p.name[4:].isdigit())
    if existing:
        gen = max(gen, existing[-1] + 1)
    gdir = path / "data" / f"gen-{gen:06d}"
    gdir.mkdir(parents=True, exist_ok=False)
    checksums, files = {}, {}
    for name, data in parts.items():
        b = _dump(data)
        rel = f"data/gen-{gen:06d}/{name}.json"
        atomic_write_bytes(path / rel, b)
        checksums[rel] = sha256_bytes(b)
        files[name] = rel
    _fsync_dir(gdir)
    if fail_after == "data":
        raise ProjectError("simulated crash after writing data, before the manifest")
    thumb_rel = None
    if thumbnail_png:
        atomic_write_bytes(path / "thumbnails" / "preview.png", thumbnail_png)
        thumb_rel = "thumbnails/preview.png"
    elif old_manifest and old_manifest.get("thumbnail") and (path / old_manifest["thumbnail"]).exists():
        thumb_rel = old_manifest["thumbnail"]
    manifest = {
        "format": FORMAT, "format_version": FORMAT_VERSION,
        "app": {"name": APP_NAME, "version": __version__},
        "project_id": doc.project_id, "name": doc.name,
        "created_utc": (old_manifest or {}).get("created_utc") or _utc(), "modified_utc": _utc(),
        "revision": doc.revision, "generation": gen, "data_dir": f"data/gen-{gen:06d}",
        "files": files, "checksums": checksums, "geometry": sorted(used), "thumbnail": thumb_rel,
        "engine_snapshot": engine_snapshot if engine_snapshot is not None else (old_manifest or {}).get("engine_snapshot"),
    }
    validate_schema("manifest", manifest)
    atomic_write_bytes(path / "manifest.json", _dump(manifest))       # commit point
    gens = sorted((p for p in (path / "data").glob("gen-*") if p.is_dir()), key=lambda p: p.name)
    for old in gens[:-KEEP_GENERATIONS]:
        shutil.rmtree(old, ignore_errors=True)
    return manifest


def read_manifest(path: Path) -> dict:
    mp = Path(path) / "manifest.json"
    if not mp.exists() and (Path(path) / "project.json").exists():
        mp = Path(path) / "project.json"        # format 1 single-file layout
    try:
        m = json.loads(mp.read_text("utf-8"))
    except FileNotFoundError:
        raise ProjectError(f"{path} is not an AUREOM CGI project (no manifest.json)") from None
    except json.JSONDecodeError as e:
        raise ProjectError(f"manifest.json is damaged: {e}") from None
    if m.get("format") != FORMAT:
        raise ProjectError("manifest.json does not describe an AUREOM CGI project")
    return m


def _read_generation(path: Path, gdir: str, files: dict, checksums: dict | None) -> dict[str, dict]:
    parts = {}
    for name in ("scene", "animation", "render", "assets"):
        rel = files.get(name, f"{gdir}/{name}.json") if files else f"{gdir}/{name}.json"
        b = (path / rel).read_bytes()
        if checksums is not None and checksums.get(rel) != sha256_bytes(b):
            raise ProjectError(f"{rel} does not match its checksum (damaged or partially written)")
        parts[name] = json.loads(b.decode("utf-8"))
        validate_schema(name, parts[name], rel)
    return parts


def load_project(path: Path) -> LoadResult:
    path = Path(path)
    manifest = read_manifest(path)
    version = manifest.get("format_version")
    migrated_from = None
    if not isinstance(version, int):
        raise ProjectError("manifest has no valid format_version")
    if version > FORMAT_VERSION:
        raise ProjectError(f"this project was saved by a newer AUREOM CGI (format {version}); "
                           f"this version reads formats up to {FORMAT_VERSION}")
    if version < FORMAT_VERSION:
        manifest, parts, meshes = migrations.migrate(path, manifest)
        migrated_from = version
        recovered = None
        warnings = [f"migrated from project format {version} to {FORMAT_VERSION}; saving will write the new format"]
    else:
        validate_schema("manifest", manifest)
        warnings, recovered = [], None
        try:
            parts = _read_generation(path, manifest["data_dir"], manifest["files"], manifest["checksums"])
        except (ProjectError, OSError, json.JSONDecodeError) as e:
            parts = None
            gens = sorted((p for p in (path / "data").glob("gen-*") if p.is_dir()), key=lambda p: p.name, reverse=True)
            for g in gens:
                if g.name == Path(manifest["data_dir"]).name:
                    continue
                try:
                    parts = _read_generation(path, f"data/{g.name}", {}, None)
                    recovered = int(g.name[4:])
                    warnings.append(f"current data generation is unreadable ({e}); recovered generation {recovered}")
                    break
                except (ProjectError, OSError, json.JSONDecodeError):
                    continue
            if parts is None:
                raise ProjectError(f"project data is unreadable and no intact earlier generation exists: {e}")
        meshes = {}
        needed = {o.get("mesh", {}).get("source", {}).get("mesh_id") for o in parts["scene"]["objects"].values()
                  if o.get("mesh") and o["mesh"]["source"].get("kind") == "mesh"}
        for mid in sorted(x for x in needed if x):
            gp = path / "geometry" / f"{mid}.json"
            if gp.exists():
                blob = json.loads(gp.read_text("utf-8"))
                validate_schema("mesh", blob, f"geometry/{mid}.json")
                try:
                    blob_to_mesh(blob)
                except GeometryError as e:
                    raise ProjectError(f"geometry/{mid}.json is invalid: {e}") from None
                meshes[mid] = blob
    missing_geometry = []
    for o in parts["scene"]["objects"].values():
        src = (o.get("mesh") or {}).get("source") or {}
        if src.get("kind") == "mesh" and src.get("mesh_id") not in meshes:
            missing_geometry.append(src.get("mesh_id"))
    if missing_geometry:
        raise ProjectError(f"mesh data missing from geometry/: {', '.join(sorted(set(missing_geometry)))}")
    try:
        doc = join_document(parts, meshes)
    except (SceneError, KeyError, TypeError, ValueError) as e:
        raise ProjectError(f"project data is invalid: {e}") from None
    for issue in doc.validate():
        warnings.append(f"{issue.severity}: {issue.message}")
    from .assets import check_assets
    missing = [r for r in check_assets(doc, path) if r["status"] != "ok"]
    return LoadResult(doc, path, manifest, warnings, missing, [], migrated_from, recovered)


def new_project_path(directory: Path, name: str) -> Path:
    safe = "".join(c if c.isalnum() or c in " -_." else "_" for c in name).strip() or "Untitled"
    return Path(directory) / f"{safe}{EXTENSION}"
