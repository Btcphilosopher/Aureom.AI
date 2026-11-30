"""Explicit document → derived-geometry synchronisation for the viewport.

The interactive viewport draws *derived* geometry:

* Objects without active viewport modifiers are tessellated locally from the
  same generators the engine uses (exact, instant).
* Objects with modifiers need the engine's evaluation. Each such object has a
  **geometry fingerprint** — a hash of everything that determines its
  evaluated local-space geometry (source, modifier stack and parameters,
  shading, and for booleans the operand's fingerprint and relative transform
  at the current frame). Transforms of independent objects are not part of it,
  so moving objects never invalidates geometry.

Requests carry the fingerprints; results are applied **only if the object's
fingerprint is still the same when the result arrives**. Otherwise the result
is rejected as stale and counted. Until a matching result arrives, the viewport
shows the unmodified proxy and marks the object "evaluating".
"""
from __future__ import annotations

import base64
import collections
import hashlib
import json
import threading
from dataclasses import dataclass, field
from typing import Callable

import numpy as np

from ..core import math3d
from ..core.primitives import blob_to_mesh, generate
from ..core.scene import Document, entity_to_dict


def active_viewport_modifiers(o) -> list:
    return [m for m in (o.mesh.modifiers if o.mesh else []) if m.enabled and m.show_in_viewport]


def geometry_fingerprint(doc: Document, oid: str, frame: int | None = None, _seen=None) -> str:
    _seen = set() if _seen is None else _seen
    o = doc.objects[oid]
    mods = active_viewport_modifiers(o)
    payload = {"source": o.mesh.source, "shading": o.mesh.shading, "angle": o.mesh.auto_smooth_angle_deg,
               "mods": [entity_to_dict(m) for m in mods]}
    overrides = doc.animated_values(frame) if frame is not None and doc.tracks else None
    deps = []
    for m in mods:
        op = m.params.get("operand_id") if m.type == "boolean" else None
        if op and op in doc.objects and op not in _seen and doc.objects[op].type == "mesh":
            _seen.add(op)
            rel = math3d.mat_mul(math3d.inverse(doc.world_matrix(oid, overrides)), doc.world_matrix(op, overrides))
            deps.append({"op": op, "fp": geometry_fingerprint(doc, op, frame, _seen),
                         "rel": [[round(v, 6) for v in row] for row in rel]})
    payload["deps"] = deps
    return hashlib.sha1(json.dumps(payload, sort_keys=True).encode()).hexdigest()


@dataclass
class DisplayMesh:
    positions: np.ndarray            # (N, 3) float32, triangle corners
    normals: np.ndarray              # (N, 3) float32
    material_indices: np.ndarray     # (N/3,) int32 per triangle
    vertex_count: int
    face_count: int
    source: str                      # "local" | "engine" | "proxy"
    fingerprint: str = ""
    bounds: tuple | None = None

    @property
    def nbytes(self) -> int:
        return self.positions.nbytes + self.normals.nbytes + self.material_indices.nbytes


def tessellate(mesh, shading: str = "flat", angle_deg: float = 30.0) -> DisplayMesh:
    """Fan-triangulate MeshArrays into split-normal arrays (numpy)."""
    verts = np.asarray(mesh.vertices, dtype=np.float32).reshape(-1, 3)
    tris, tri_face = [], []
    for fi, f in enumerate(mesh.faces):
        for k in range(1, len(f) - 1):
            tris.append((f[0], f[k], f[k + 1]))
            tri_face.append(fi)
    if not tris:
        z = np.zeros((0, 3), np.float32)
        return DisplayMesh(z, z, np.zeros(0, np.int32), len(mesh.vertices), len(mesh.faces), "local")
    t = np.asarray(tris, dtype=np.int64)
    tf = np.asarray(tri_face, dtype=np.int64)
    p = verts[t]                                            # (T, 3, 3)
    fn_tri = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
    face_n = np.zeros((len(mesh.faces), 3), np.float32)
    np.add.at(face_n, tf, fn_tri)
    face_n /= np.maximum(np.linalg.norm(face_n, axis=1, keepdims=True), 1e-12)
    if shading == "flat":
        n = np.repeat(face_n[tf], 3, axis=0)
    else:
        vn = np.zeros_like(verts)
        np.add.at(vn, t.reshape(-1), np.repeat(fn_tri, 3, axis=0))
        vn /= np.maximum(np.linalg.norm(vn, axis=1, keepdims=True), 1e-12)
        n = vn[t.reshape(-1)]
        if shading == "auto":
            cos_lim = np.cos(np.radians(angle_deg))
            fnc = np.repeat(face_n[tf], 3, axis=0)
            sharp = np.einsum("ij,ij->i", n, fnc) < cos_lim
            n[sharp] = fnc[sharp]
    mats = np.asarray(mesh.material_indices or [0] * len(mesh.faces), dtype=np.int32)[tf]
    pos = p.reshape(-1, 3).astype(np.float32)
    return DisplayMesh(pos, n.astype(np.float32), mats, len(mesh.vertices), len(mesh.faces), "local",
                       bounds=(verts.min(0).tolist(), verts.max(0).tolist()))


def decode_engine_mesh(item: dict) -> DisplayMesh:
    def arr(key, dtype, cols):
        a = np.frombuffer(base64.b64decode(item[key]), dtype=dtype)
        return a.reshape(-1, cols) if cols > 1 else a
    pos = arr("positions", "<f4", 3).astype(np.float32)
    nrm = arr("normals", "<f4", 3).astype(np.float32)
    mats = arr("material_indices", "<i4", 1).astype(np.int32)
    return DisplayMesh(pos, nrm, mats, item["vertex_count"], item["face_count"], "engine", item.get("fingerprint", ""),
                       tuple(item["bounds"]) if item.get("bounds") else None)


class GeometrySync:
    """Keeps evaluated viewport geometry consistent with the document."""

    def __init__(self, doc_getter: Callable[[], Document], submit: Callable | None,
                 snapshot: Callable[[], dict], max_cache_bytes: int = 256 * 1024 * 1024):
        self.doc_getter = doc_getter
        self.submit = submit                    # (objects, frame, on_done) -> handle | None
        self.snapshot = snapshot
        self.max_cache_bytes = max_cache_bytes
        self.cache: "collections.OrderedDict[str, DisplayMesh]" = collections.OrderedDict()
        self.local_cache: dict[str, DisplayMesh] = {}
        self.in_flight: set[str] = set()
        self.diagnostics: dict[str, list] = {}
        self.errors: dict[str, str] = {}
        self.rejected = 0
        self.applied = 0
        self._lock = threading.Lock()
        self.listeners: list[Callable[[set], None]] = []

    # ------------------------------------------------------------ queries
    def current_fingerprints(self, frame: int | None = None) -> dict[str, str]:
        doc = self.doc_getter()
        return {oid: geometry_fingerprint(doc, oid, frame) for oid, o in doc.objects.items()
                if o.type == "mesh" and active_viewport_modifiers(o)}

    def local_mesh(self, oid: str) -> DisplayMesh:
        doc = self.doc_getter()
        o = doc.objects[oid]
        key = json.dumps([o.mesh.source, o.mesh.shading, o.mesh.auto_smooth_angle_deg], sort_keys=True)
        dm = self.local_cache.get(key)
        if dm is None:
            src = o.mesh.source
            if src["kind"] == "primitive":
                arrays = generate(src["primitive"], src["params"])
            else:
                blob = doc.meshes.get(src["mesh_id"])
                arrays = blob_to_mesh(blob) if blob else None
            if arrays is None:
                z = np.zeros((0, 3), np.float32)
                dm = DisplayMesh(z, z, np.zeros(0, np.int32), 0, 0, "local")
            else:
                dm = tessellate(arrays, o.mesh.shading, o.mesh.auto_smooth_angle_deg)
            if len(self.local_cache) > 512:
                self.local_cache.clear()
            self.local_cache[key] = dm
        return dm

    def mesh_for(self, oid: str, frame: int | None = None) -> tuple[DisplayMesh, str]:
        """(mesh, status) where status is 'exact' | 'evaluated' | 'evaluating' | 'error'."""
        doc = self.doc_getter()
        o = doc.objects[oid]
        if not active_viewport_modifiers(o):
            return self.local_mesh(oid), "exact"
        fp = geometry_fingerprint(doc, oid, frame)
        with self._lock:
            dm = self.cache.get(fp)
            if dm is not None:
                self.cache.move_to_end(fp)
                return dm, "evaluated"
        if oid in self.errors:
            return self.local_mesh(oid), "error"
        return self.local_mesh(oid), "evaluating"

    # ------------------------------------------------------------ scheduling
    def request(self, frame: int = 1):
        """Ask the engine for every modified object whose geometry is not cached."""
        if self.submit is None:
            return None
        fps = self.current_fingerprints(frame)
        with self._lock:
            need = [{"id": oid, "fingerprint": fp} for oid, fp in fps.items()
                    if fp not in self.cache and fp not in self.in_flight]
            for item in need:
                self.in_flight.add(item["fingerprint"])
        if not need:
            return None

        def done(handle, need=need, frame=frame):
            self._on_result(handle, need, frame)
        return self.submit(need, frame, done)

    def _on_result(self, handle, need, frame):
        changed = set()
        with self._lock:
            for item in need:
                self.in_flight.discard(item["fingerprint"])
        if handle.state != "completed":
            err = (handle.error or {}).get("message", handle.state)
            for item in need:
                self.errors[item["id"]] = err
            self._notify({i["id"] for i in need})
            return
        current = self.current_fingerprints(frame)
        data = handle.result or {}
        for d in data.get("diagnostics", []):
            if d.get("entity_id"):
                self.diagnostics.setdefault(d["entity_id"], [])
        for item in data.get("meshes", []):
            oid, fp = item.get("id"), item.get("fingerprint")
            if current.get(oid) != fp:
                self.rejected += 1          # stale: the object changed while evaluating
                continue
            if "error" in item:
                self.errors[oid] = item["error"]
                changed.add(oid)
                continue
            dm = decode_engine_mesh(item)
            with self._lock:
                self.cache[fp] = dm
                self._evict()
            self.errors.pop(oid, None)
            self.applied += 1
            changed.add(oid)
        diags: dict[str, list] = {}
        for d in data.get("diagnostics", []):
            if d.get("entity_id"):
                diags.setdefault(d["entity_id"], []).append(d)
        for item in need:
            if current.get(item["id"]) == item["fingerprint"]:
                self.diagnostics[item["id"]] = diags.get(item["id"], [])
        self._notify(changed)

    def _evict(self):
        total = sum(m.nbytes for m in self.cache.values())
        while total > self.max_cache_bytes and len(self.cache) > 1:
            _, m = self.cache.popitem(last=False)
            total -= m.nbytes

    def _notify(self, changed: set):
        for fn in list(self.listeners):
            fn(changed)

    def clear(self):
        with self._lock:
            self.cache.clear()
            self.in_flight.clear()
        self.local_cache.clear()
        self.errors.clear()
        self.diagnostics.clear()
