"""Asset management: copying into the project, inspection, missing-file
detection, relinking, and pre-import validation of model files.

Image assets are inspected by header only. Model files (glTF/GLB/OBJ) are
validated *before* any importer runs: size limits, container structure, and
every external reference (buffers, images, MTL libraries) must be a relative
path inside the model's folder — absolute paths, ``..`` traversal and remote
URLs are refused (nothing is ever fetched). No content is executed.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import struct
import urllib.parse
from dataclasses import dataclass, field
from pathlib import Path

from ..core.ids import new_id
from ..core.imageio import ImageError, inspect_image
from ..core.scene import Asset, Document, TEXTURE_SLOTS

KIND_DIRS = {"image": "textures", "environment": "environments", "model": "models", "heightmap": "heightmaps"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg"}
ENV_EXTS = {".hdr", ".exr", ".png", ".jpg", ".jpeg"}
MODEL_EXTS = {".gltf": "gltf", ".glb": "glb", ".obj": "obj"}

LIMITS = {
    "image_bytes": 512 * 1024 * 1024,
    "image_pixels": 16384 * 16384,
    "model_bytes": 1024 * 1024 * 1024,
    "gltf_json_bytes": 64 * 1024 * 1024,
    "data_uri_bytes": 256 * 1024 * 1024,
}


class AssetError(Exception):
    pass


def sha256_file(path: Path) -> str:
    from .store import sha256_file as _s
    return _s(path)


def _unique_dest(dest_dir: Path, name: str, sha: str) -> Path:
    stem, ext = os.path.splitext(name)
    stem = re.sub(r"[^A-Za-z0-9_.-]+", "_", stem)[:60] or "asset"
    cand = dest_dir / f"{stem}{ext.lower()}"
    if cand.exists():
        if sha256_file(cand) == sha:
            return cand
        cand = dest_dir / f"{stem}-{sha[:8]}{ext.lower()}"
    return cand


def inspect_asset_file(src: Path, kind: str) -> dict:
    src = Path(src)
    if not src.is_file():
        raise AssetError(f"file not found: {src}")
    size = src.stat().st_size
    ext = src.suffix.lower()
    if kind in ("image", "heightmap"):
        if ext not in IMAGE_EXTS:
            raise AssetError(f"{src.name}: textures must be PNG or JPEG")
    elif kind == "environment":
        if ext not in ENV_EXTS:
            raise AssetError(f"{src.name}: environment images must be HDR, EXR, PNG or JPEG")
    if size > LIMITS["image_bytes"]:
        raise AssetError(f"{src.name} is {size / 2**20:.0f} MiB; the limit is {LIMITS['image_bytes'] / 2**20:.0f} MiB")
    if size == 0:
        raise AssetError(f"{src.name} is empty")
    try:
        info = inspect_image(src)
    except ImageError as e:
        raise AssetError(f"{src.name}: {e}") from None
    if info["width"] * info["height"] > LIMITS["image_pixels"]:
        raise AssetError(f"{src.name} is {info['width']}×{info['height']}; above the pixel limit")
    return info


def import_asset_file(src: Path, kind: str, project_root: Path | None, licence: str = "", name: str | None = None) -> Asset:
    """Create an Asset for ``src``. With a project root the file is copied into
    the project (content-deduplicated); without one (unsaved project) the
    absolute path is referenced and the file is copied on first save."""
    src = Path(src).resolve()
    info = inspect_asset_file(src, kind) if kind != "model" else {}
    sha = sha256_file(src)
    path = str(src)
    if project_root is not None:
        dest_dir = Path(project_root) / "assets" / KIND_DIRS[kind]
        dest_dir.mkdir(parents=True, exist_ok=True)
        dest = _unique_dest(dest_dir, src.name, sha)
        if not dest.exists():
            tmp = dest.with_name(dest.name + ".partial")
            shutil.copy2(src, tmp)
            os.replace(tmp, dest)
        path = dest.relative_to(project_root).as_posix()
    return Asset(id=new_id("asset"), name=name or src.stem, kind=kind, path=path, original_path=str(src), sha256=sha,
                 size_bytes=src.stat().st_size, info=info, licence=licence)


def resolve(asset: Asset, project_root: Path | None) -> Path | None:
    p = Path(asset.path)
    if p.is_absolute():
        return p
    return (Path(project_root) / p) if project_root else None


def check_assets(doc: Document, project_root: Path | None) -> list[dict]:
    """Status of every asset: ok | missing | changed (hash differs)."""
    users: dict[str, list[str]] = {}
    for m in doc.materials.values():
        for slot in TEXTURE_SLOTS:
            if m.values.get(slot):
                users.setdefault(m.values[slot], []).append(f"material '{m.name}' {slot.replace('_texture', '')}")
    if doc.world.get("environment_asset_id"):
        users.setdefault(doc.world["environment_asset_id"], []).append("world environment")
    out = []
    for a in doc.assets.values():
        p = resolve(a, project_root)
        if p is None or not p.is_file():
            status = "missing"
        elif a.size_bytes and p.stat().st_size != a.size_bytes:
            status = "changed"
        else:
            status = "ok"
        out.append({"asset_id": a.id, "name": a.name, "kind": a.kind, "path": a.path, "resolved": str(p) if p else None,
                    "status": status, "used_by": users.get(a.id, [])})
    return out


def relink_candidate(asset: Asset, search_dir: Path) -> Path | None:
    """Find a file for a missing asset in ``search_dir`` by name, preferring
    an identical hash."""
    name = Path(asset.path).name
    orig = Path(asset.original_path).name if asset.original_path else None
    hits = [p for p in Path(search_dir).rglob("*") if p.is_file() and p.name in {name, orig}]
    for p in hits:
        if asset.sha256 and sha256_file(p) == asset.sha256:
            return p
    return hits[0] if hits else None


def prepare_relink(asset: Asset, new_file: Path, project_root: Path | None) -> dict:
    """Validate a replacement file and copy it into the project. Returns the
    fields for Editor.relink_asset."""
    new_file = Path(new_file)
    info = inspect_asset_file(new_file, asset.kind) if asset.kind != "model" else {}
    tmp_asset = import_asset_file(new_file, asset.kind, project_root)
    return {"path": tmp_asset.path, "sha256": tmp_asset.sha256, "size_bytes": tmp_asset.size_bytes, "info": info}


def adopt_external_assets(doc: Document, project_root: Path) -> list[tuple[str, str]]:
    """Copy assets referenced by absolute path into the project (first save).
    Returns [(asset_id, new_relative_path)]; missing files are skipped."""
    changes = []
    for a in doc.assets.values():
        p = Path(a.path)
        if p.is_absolute() and p.is_file():
            dest_dir = Path(project_root) / "assets" / KIND_DIRS[a.kind]
            dest_dir.mkdir(parents=True, exist_ok=True)
            dest = _unique_dest(dest_dir, p.name, a.sha256 or sha256_file(p))
            if not dest.exists():
                shutil.copy2(p, dest)
            changes.append((a.id, dest.relative_to(project_root).as_posix()))
    return changes


# ------------------------------------------------------------------ models
@dataclass
class ModelCheck:
    path: Path
    format: str
    size_bytes: int
    companions: list = field(default_factory=list)      # relative paths of referenced files
    diagnostics: list = field(default_factory=list)

    def error(self, code, msg):
        self.diagnostics.append({"severity": "error", "code": code, "message": msg})

    def warn(self, code, msg):
        self.diagnostics.append({"severity": "warning", "code": code, "message": msg})

    @property
    def ok(self) -> bool:
        return not any(d["severity"] == "error" for d in self.diagnostics)


def _safe_relative(uri: str) -> str | None:
    if uri.startswith("data:"):
        return None
    parsed = urllib.parse.urlparse(uri)
    if parsed.scheme or parsed.netloc:
        raise AssetError(f"external reference '{uri}' uses a URL scheme; remote resources are never fetched")
    rel = urllib.parse.unquote(parsed.path)
    p = Path(rel)
    if p.is_absolute() or rel.startswith(("/", "\\")) or re.match(r"^[A-Za-z]:", rel):
        raise AssetError(f"external reference '{uri}' is an absolute path")
    if ".." in p.parts:
        raise AssetError(f"external reference '{uri}' escapes the model folder")
    return p.as_posix()


def _check_gltf_json(doc: dict, check: ModelCheck, base: Path):
    asset = doc.get("asset") or {}
    if str(asset.get("version", "")).split(".")[0] != "2":
        check.error("gltf_version", f"glTF version {asset.get('version')!r} is not supported (2.x required)")
    for key in ("buffers", "images"):
        for i, item in enumerate(doc.get(key) or []):
            uri = item.get("uri")
            if not uri:
                continue
            if uri.startswith("data:"):
                approx = len(uri) * 3 // 4
                if approx > LIMITS["data_uri_bytes"]:
                    check.error("data_uri_too_large", f"{key}[{i}] embedded data is {approx / 2**20:.0f} MiB")
                continue
            try:
                rel = _safe_relative(uri)
            except AssetError as e:
                check.error("unsafe_reference", str(e))
                continue
            if not (base / rel).is_file():
                check.error("missing_companion", f"{key}[{i}] refers to '{rel}', which is not next to the model")
            else:
                check.companions.append(rel)
    if doc.get("extensionsRequired"):
        supported = {"KHR_materials_emissive_strength", "KHR_texture_transform", "KHR_materials_transmission",
                     "KHR_mesh_quantization", "KHR_materials_ior"}
        unknown = [e for e in doc["extensionsRequired"] if e not in supported]
        if unknown:
            check.warn("required_extensions", f"file requires extensions {unknown}; import may fail or be incomplete")
    if doc.get("animations"):
        check.warn("animation_ignored", f"{len(doc['animations'])} animation(s) will not be imported")
    if doc.get("skins"):
        check.warn("skins_ignored", "skinned meshes import in bind pose; rigs are not supported")


def check_model_file(path: Path, max_bytes: int | None = None) -> ModelCheck:
    path = Path(path)
    fmt = MODEL_EXTS.get(path.suffix.lower())
    if fmt is None:
        raise AssetError(f"{path.name}: unsupported model format (use .gltf, .glb or .obj)")
    if not path.is_file():
        raise AssetError(f"file not found: {path}")
    size = path.stat().st_size
    check = ModelCheck(path, fmt, size)
    limit = max_bytes or LIMITS["model_bytes"]
    if size == 0:
        check.error("empty_file", "the file is empty")
        return check
    if size > limit:
        check.error("too_large", f"file is {size / 2**20:.0f} MiB; the import limit is {limit / 2**20:.0f} MiB")
        return check
    base = path.parent
    if fmt == "glb":
        with open(path, "rb") as f:
            head = f.read(20)
            if len(head) < 20 or head[:4] != b"glTF":
                check.error("bad_header", "not a binary glTF file (missing 'glTF' magic)")
                return check
            version, length, chunk_len, chunk_type = struct.unpack("<IIII", head[4:20])
            if version != 2:
                check.error("gltf_version", f"GLB container version {version} is not supported")
            if length != size:
                check.error("truncated", f"GLB header declares {length} bytes but the file has {size} (truncated or corrupt)")
                return check
            if chunk_type != 0x4E4F534A or chunk_len > LIMITS["gltf_json_bytes"] or 20 + chunk_len > size:
                check.error("bad_json_chunk", "GLB JSON chunk is missing or invalid")
                return check
            try:
                doc = json.loads(f.read(chunk_len).decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as e:
                check.error("bad_json_chunk", f"GLB JSON chunk is not valid JSON: {e}")
                return check
        _check_gltf_json(doc, check, base)
    elif fmt == "gltf":
        if size > LIMITS["gltf_json_bytes"]:
            check.error("too_large", "glTF JSON file is too large")
            return check
        try:
            doc = json.loads(path.read_text("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as e:
            check.error("bad_json", f"not valid glTF JSON: {e}")
            return check
        _check_gltf_json(doc, check, base)
    else:
        with open(path, "rb") as f:
            sample = f.read(1 << 20)
        if b"\x00" in sample:
            check.error("binary_obj", "OBJ files are text; this file contains binary data")
            return check
        text = sample.decode("utf-8", "replace")
        if not re.search(r"^\s*v\s", text, re.M) and size <= len(sample):
            check.error("no_geometry", "no vertex ('v') records found")
        for line in path.read_text("utf-8", "replace").splitlines():
            if line.startswith("mtllib"):
                for ref in line.split()[1:]:
                    try:
                        rel = _safe_relative(ref)
                    except AssetError as e:
                        check.error("unsafe_reference", str(e))
                        continue
                    if rel and (base / rel).is_file():
                        check.companions.append(rel)
                        for ml in (base / rel).read_text("utf-8", "replace").splitlines():
                            parts = ml.split()
                            if parts and parts[0].startswith("map_") and len(parts) > 1:
                                try:
                                    t = _safe_relative(parts[-1])
                                except AssetError as e:
                                    check.error("unsafe_reference", str(e))
                                    continue
                                if t and (base / t).is_file():
                                    check.companions.append(t)
                                else:
                                    check.warn("missing_texture", f"material library references missing texture '{parts[-1]}'")
                    else:
                        check.warn("missing_mtl", f"material library '{ref}' not found; materials will be defaults")
    return check


def copy_model_into(check: ModelCheck, dest_root: Path) -> Path:
    """Copy a validated model and its companions into ``dest_root/<stem>/``."""
    if not check.ok:
        raise AssetError("model failed validation")
    sha = sha256_file(check.path)
    d = Path(dest_root) / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', check.path.stem)[:50]}-{sha[:8]}"
    d.mkdir(parents=True, exist_ok=True)
    shutil.copy2(check.path, d / check.path.name)
    for rel in check.companions:
        target = d / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(check.path.parent / rel, target)
    return d / check.path.name
