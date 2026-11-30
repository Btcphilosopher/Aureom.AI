# SPDX-License-Identifier: GPL-3.0-or-later
"""Evaluated-mesh extraction (Blender → AUREOM)."""
from __future__ import annotations

import base64

import numpy as np

from ...core.primitives import MESH_SCHEMA
from . import compat


def _b64(arr: np.ndarray, dtype: str) -> str:
    return base64.b64encode(np.ascontiguousarray(arr, dtype=dtype).tobytes()).decode("ascii")


def triangles(obj, depsgraph) -> dict:
    """Triangulated, split-normal arrays of an object's evaluated geometry in
    object-local space, ready for the interactive viewport."""
    ev = obj.evaluated_get(depsgraph)
    me = ev.to_mesh()
    try:
        me.calc_loop_triangles()
        nv, nl, nt, npoly = len(me.vertices), len(me.loops), len(me.loop_triangles), len(me.polygons)
        co = np.empty(nv * 3, np.float32)
        me.vertices.foreach_get("co", co)
        lv = np.empty(nl, np.int32)
        me.loops.foreach_get("vertex_index", lv)
        tl = np.empty(nt * 3, np.int32)
        me.loop_triangles.foreach_get("loops", tl)
        tp = np.empty(nt, np.int32)
        me.loop_triangles.foreach_get("polygon_index", tp)
        pm = np.empty(npoly, np.int32)
        me.polygons.foreach_get("material_index", pm)
        cn = compat.corner_normals(me).reshape(-1, 3) if nl else np.zeros((0, 3), np.float32)
        pos = co.reshape(-1, 3)[lv[tl]] if nt else np.zeros((0, 3), np.float32)
        nrm = cn[tl] if nt else np.zeros((0, 3), np.float32)
        mats = pm[tp] if nt else np.zeros(0, np.int32)
        bounds = [co.reshape(-1, 3).min(0).tolist(), co.reshape(-1, 3).max(0).tolist()] if nv else None
        return {"vertex_count": nv, "face_count": npoly, "triangle_count": nt, "bounds": bounds,
                "positions": _b64(pos, "<f4"), "normals": _b64(nrm, "<f4"), "material_indices": _b64(mats, "<i4")}
    finally:
        ev.to_mesh_clear()


def polygon_blob(obj, depsgraph) -> dict:
    """Evaluated geometry as an ``aureom.mesh/1`` blob (polygons + UVs)."""
    ev = obj.evaluated_get(depsgraph)
    me = ev.to_mesh()
    try:
        nv, nl, npoly = len(me.vertices), len(me.loops), len(me.polygons)
        co = np.empty(nv * 3, np.float32)
        me.vertices.foreach_get("co", co)
        lv = np.empty(nl, np.int32)
        me.loops.foreach_get("vertex_index", lv)
        starts = np.empty(npoly, np.int32)
        sizes = np.empty(npoly, np.int32)
        me.polygons.foreach_get("loop_start", starts)
        me.polygons.foreach_get("loop_total", sizes)
        order = np.concatenate([np.arange(s, s + n) for s, n in zip(starts, sizes)]) if npoly else np.zeros(0, np.int64)
        pm = np.empty(npoly, np.int32)
        me.polygons.foreach_get("material_index", pm)
        blob = {"schema": MESH_SCHEMA, "vertex_count": nv, "face_count": npoly,
                "positions": _b64(co, "<f4"), "face_sizes": _b64(sizes, "<i4"), "indices": _b64(lv[order], "<i4"),
                "material_indices": _b64(pm, "<i4")}
        uvl = me.uv_layers.active
        if uvl is not None and nl:
            uv = np.empty(nl * 2, np.float32)
            uvl.data.foreach_get("uv", uv)
            blob["uvs"] = _b64(uv.reshape(-1, 2)[order], "<f4")
        return blob
    finally:
        ev.to_mesh_clear()


def world_bounds(obj, depsgraph=None):
    import mathutils
    pts = [obj.matrix_world @ mathutils.Vector(c) for c in obj.bound_box]
    return ([min(p[i] for p in pts) for i in range(3)], [max(p[i] for p in pts) for i in range(3)])


def aabb_overlap(a, b, eps=1e-6) -> bool:
    return all(a[0][i] <= b[1][i] + eps and b[0][i] <= a[1][i] + eps for i in range(3))
