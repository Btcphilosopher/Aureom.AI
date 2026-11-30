"""Primitive mesh generators and the mesh-blob encoding.

The same generators run in the GUI process (interactive-viewport proxies) and
inside the Blender worker (``Mesh.from_pydata``), so topology, winding, UVs and
dimensions are identical on both sides. Polygons are counter-clockwise when
seen from outside (outward normals, right-handed, +Z up).

Default sizes are 1 m (cube edge 1 m, sphere diameter 1 m), so a new primitive
spans −0.5..+0.5 m about its origin. The cube also takes per-axis dimensions.

Stdlib only (shared with the Blender worker).
"""
from __future__ import annotations

import base64
import hashlib
import json
import math
import struct
from dataclasses import dataclass, field

# name -> {param: (type, default, min, max)}
PRIMITIVE_PARAMS: dict[str, dict[str, tuple]] = {
    "cube": {"size": (float, 1.0, 1e-4, 1e4), "size_x": (float, 1.0, 1e-4, 1e4), "size_y": (float, 1.0, 1e-4, 1e4),
             "size_z": (float, 1.0, 1e-4, 1e4)},
    "plane": {"size": (float, 1.0, 1e-4, 1e5)},
    "sphere": {"radius": (float, 0.5, 1e-4, 1e4), "segments": (int, 32, 3, 256), "rings": (int, 16, 2, 128)},
    "cylinder": {"radius": (float, 0.5, 1e-4, 1e4), "depth": (float, 1.0, 1e-4, 1e4), "vertices": (int, 32, 3, 256),
                 "cap_ends": (bool, True, None, None)},
    "cone": {"radius_bottom": (float, 0.5, 0.0, 1e4), "radius_top": (float, 0.0, 0.0, 1e4),
             "depth": (float, 1.0, 1e-4, 1e4), "vertices": (int, 32, 3, 256), "cap_ends": (bool, True, None, None)},
    "torus": {"major_radius": (float, 0.5, 1e-4, 1e4), "minor_radius": (float, 0.125, 1e-4, 1e4),
              "major_segments": (int, 48, 3, 256), "minor_segments": (int, 12, 3, 128)},
}
PRIMITIVES = tuple(PRIMITIVE_PARAMS)


class GeometryError(ValueError):
    """Raised for invalid primitive parameters or unusable geometry."""


@dataclass
class MeshArrays:
    vertices: list = field(default_factory=list)          # [(x, y, z)]
    faces: list = field(default_factory=list)             # [(i0, i1, i2, ...)]
    uvs: list | None = None                               # per face: [(u, v), ...] matching corners
    material_indices: list | None = None                  # per face slot index

    @property
    def vertex_count(self) -> int:
        return len(self.vertices)

    @property
    def face_count(self) -> int:
        return len(self.faces)

    def bounds(self):
        if not self.vertices:
            return None
        xs, ys, zs = zip(*self.vertices)
        return (min(xs), min(ys), min(zs)), (max(xs), max(ys), max(zs))

    def triangle_count(self) -> int:
        return sum(len(f) - 2 for f in self.faces)


def validate_params(primitive: str, params: dict | None) -> dict:
    """Return a complete, coerced parameter dict or raise GeometryError."""
    if primitive not in PRIMITIVE_PARAMS:
        raise GeometryError(f"unknown primitive {primitive!r}; expected one of {', '.join(PRIMITIVES)}")
    spec = PRIMITIVE_PARAMS[primitive]
    params = dict(params or {})
    unknown = set(params) - set(spec)
    if unknown:
        raise GeometryError(f"{primitive}: unknown parameter(s) {sorted(unknown)}")
    out = {}
    for name, (typ, default, lo, hi) in spec.items():
        value = params.get(name, default)
        if typ is bool:
            if not isinstance(value, bool):
                raise GeometryError(f"{primitive}.{name} must be true/false")
        else:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise GeometryError(f"{primitive}.{name} must be a number")
            if typ is int and float(value) != int(value):
                raise GeometryError(f"{primitive}.{name} must be a whole number")
            value = typ(value)
            if not math.isfinite(value) or value < lo or value > hi:
                raise GeometryError(f"{primitive}.{name}={value} outside [{lo}, {hi}]")
        out[name] = value
    if primitive == "cone" and out["radius_bottom"] == 0 and out["radius_top"] == 0:
        raise GeometryError("cone: at least one radius must be greater than zero")
    if primitive == "torus" and out["minor_radius"] >= out["major_radius"]:
        raise GeometryError("torus: minor radius must be smaller than major radius (self-intersecting)")
    return out


def generate(primitive: str, params: dict | None = None) -> MeshArrays:
    p = validate_params(primitive, params)
    return _GENERATORS[primitive](**p)


def _cube(size: float, size_x: float = 1.0, size_y: float = 1.0, size_z: float = 1.0) -> MeshArrays:
    """Box of dimensions size·(size_x, size_y, size_z) metres. Modelling real
    proportions here (instead of non-uniform object scale) keeps bevel and
    solidify widths undistorted, because modifiers work in object space."""
    x, y, z = size * size_x / 2.0, size * size_y / 2.0, size * size_z / 2.0
    v = [(-x, -y, -z), (x, -y, -z), (x, y, -z), (-x, y, -z), (-x, -y, z), (x, -y, z), (x, y, z), (-x, y, z)]
    faces = [(4, 5, 6, 7), (0, 3, 2, 1), (0, 1, 5, 4), (2, 3, 7, 6), (1, 2, 6, 5), (3, 0, 4, 7)]
    quad_uv = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]
    return MeshArrays(v, faces, [list(quad_uv) for _ in faces], [0] * len(faces))


def _plane(size: float) -> MeshArrays:
    h = size / 2.0
    v = [(-h, -h, 0.0), (h, -h, 0.0), (h, h, 0.0), (-h, h, 0.0)]
    return MeshArrays(v, [(0, 1, 2, 3)], [[(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)]], [0])


def _sphere(radius: float, segments: int, rings: int) -> MeshArrays:
    verts = [(0.0, 0.0, radius)]
    for i in range(1, rings):
        phi = math.pi * i / rings
        for j in range(segments):
            th = 2 * math.pi * j / segments
            verts.append((radius * math.sin(phi) * math.cos(th), radius * math.sin(phi) * math.sin(th), radius * math.cos(phi)))
    bottom = len(verts)
    verts.append((0.0, 0.0, -radius))

    def ring(i, j):  # i in [0, rings-2]
        return 1 + i * segments + (j % segments)

    faces, uvs = [], []
    for j in range(segments):
        faces.append((0, ring(0, j), ring(0, j + 1)))
        uvs.append([((j + 0.5) / segments, 1.0), (j / segments, 1 - 1 / rings), ((j + 1) / segments, 1 - 1 / rings)])
    for i in range(rings - 2):
        v_up, v_lo = 1 - (i + 1) / rings, 1 - (i + 2) / rings
        for j in range(segments):
            faces.append((ring(i, j), ring(i + 1, j), ring(i + 1, j + 1), ring(i, j + 1)))
            uvs.append([(j / segments, v_up), (j / segments, v_lo), ((j + 1) / segments, v_lo), ((j + 1) / segments, v_up)])
    last = rings - 2
    for j in range(segments):
        faces.append((bottom, ring(last, j + 1), ring(last, j)))
        uvs.append([((j + 0.5) / segments, 0.0), ((j + 1) / segments, 1 / rings), (j / segments, 1 / rings)])
    return MeshArrays(verts, faces, uvs, [0] * len(faces))


def _frustum(r_bottom: float, r_top: float, depth: float, n: int, cap_ends: bool) -> MeshArrays:
    h = depth / 2.0
    verts, faces, uvs = [], [], []
    for j in range(n):
        th = 2 * math.pi * j / n
        verts.append((r_bottom * math.cos(th), r_bottom * math.sin(th), -h))
    apex_top = r_top == 0.0
    apex_bottom = r_bottom == 0.0
    if apex_bottom:
        verts = [(0.0, 0.0, -h)]
    if apex_top:
        verts.append((0.0, 0.0, h))
        top0 = len(verts) - 1
    else:
        top0 = len(verts)
        for j in range(n):
            th = 2 * math.pi * j / n
            verts.append((r_top * math.cos(th), r_top * math.sin(th), h))

    def b(j):
        return 0 if apex_bottom else j % n

    def t(j):
        return top0 if apex_top else top0 + (j % n)

    for j in range(n):
        u0, u1 = j / n, (j + 1) / n
        if apex_top:
            faces.append((b(j), b(j + 1), t(j)))
            uvs.append([(u0, 0.0), (u1, 0.0), ((u0 + u1) / 2, 1.0)])
        elif apex_bottom:
            faces.append((b(j), t(j + 1), t(j)))
            uvs.append([((u0 + u1) / 2, 0.0), (u1, 1.0), (u0, 1.0)])
        else:
            faces.append((b(j), b(j + 1), t(j + 1), t(j)))
            uvs.append([(u0, 0.0), (u1, 0.0), (u1, 1.0), (u0, 1.0)])
    if cap_ends:
        def cap_uv(j):
            th = 2 * math.pi * j / n
            return (0.5 + 0.5 * math.cos(th), 0.5 + 0.5 * math.sin(th))
        if not apex_top:
            faces.append(tuple(t(j) for j in range(n)))
            uvs.append([cap_uv(j) for j in range(n)])
        if not apex_bottom:
            faces.append(tuple(b(j) for j in reversed(range(n))))
            uvs.append([cap_uv(j) for j in reversed(range(n))])
    return MeshArrays(verts, faces, uvs, [0] * len(faces))


def _cylinder(radius, depth, vertices, cap_ends):
    return _frustum(radius, radius, depth, vertices, cap_ends)


def _cone(radius_bottom, radius_top, depth, vertices, cap_ends):
    return _frustum(radius_bottom, radius_top, depth, vertices, cap_ends)


def _torus(major_radius, minor_radius, major_segments, minor_segments) -> MeshArrays:
    M, m = major_segments, minor_segments
    verts = []
    for i in range(M):
        th = 2 * math.pi * i / M
        for j in range(m):
            ph = 2 * math.pi * j / m
            rr = major_radius + minor_radius * math.cos(ph)
            verts.append((rr * math.cos(th), rr * math.sin(th), minor_radius * math.sin(ph)))

    def idx(i, j):
        return (i % M) * m + (j % m)

    faces, uvs = [], []
    for i in range(M):
        for j in range(m):
            faces.append((idx(i, j), idx(i + 1, j), idx(i + 1, j + 1), idx(i, j + 1)))
            uvs.append([(i / M, j / m), ((i + 1) / M, j / m), ((i + 1) / M, (j + 1) / m), (i / M, (j + 1) / m)])
    return MeshArrays(verts, faces, uvs, [0] * len(faces))


_GENERATORS = {"cube": _cube, "plane": _plane, "sphere": _sphere, "cylinder": _cylinder, "cone": _cone, "torus": _torus}


def grid(size_x: float, size_y: float, div_x: int, div_y: int, heights=None) -> MeshArrays:
    """Regular grid in XY centred on the origin; ``heights`` (row-major,
    (div_y+1)×(div_x+1)) displaces vertices along +Z (terrain)."""
    if div_x < 1 or div_y < 1:
        raise GeometryError("grid needs at least one division per axis")
    nx, ny = div_x + 1, div_y + 1
    if heights is not None and len(heights) != nx * ny:
        raise GeometryError(f"height array has {len(heights)} samples; expected {nx * ny}")
    verts = []
    for j in range(ny):
        for i in range(nx):
            z = float(heights[j * nx + i]) if heights is not None else 0.0
            verts.append((-size_x / 2 + size_x * i / div_x, -size_y / 2 + size_y * j / div_y, z))
    faces, uvs = [], []
    for j in range(div_y):
        for i in range(div_x):
            a = j * nx + i
            faces.append((a, a + 1, a + 1 + nx, a + nx))
            uvs.append([(i / div_x, j / div_y), ((i + 1) / div_x, j / div_y), ((i + 1) / div_x, (j + 1) / div_y), (i / div_x, (j + 1) / div_y)])
    return MeshArrays(verts, faces, uvs, [0] * len(faces))


# ---------------------------------------------------------------- mesh blobs
MESH_SCHEMA = "aureom.mesh/1"


def _b64(fmt: str, values) -> str:
    return base64.b64encode(struct.pack("<%d%s" % (len(values), fmt), *values)).decode("ascii")


def _unb64(fmt: str, text: str) -> list:
    raw = base64.b64decode(text.encode("ascii"))
    size = struct.calcsize("<" + fmt)
    return list(struct.unpack("<%d%s" % (len(raw) // size, fmt), raw))


def mesh_to_blob(mesh: MeshArrays) -> dict:
    """Encode as a JSON-safe dict with base64 little-endian arrays.

    ``positions`` float32 xyz; ``face_sizes`` int32; ``indices`` int32;
    ``uvs`` float32 uv per face corner (optional); ``material_indices`` int32.
    """
    flat_pos = [c for v in mesh.vertices for c in v]
    blob = {
        "schema": MESH_SCHEMA,
        "vertex_count": len(mesh.vertices),
        "face_count": len(mesh.faces),
        "positions": _b64("f", flat_pos),
        "face_sizes": _b64("i", [len(f) for f in mesh.faces]),
        "indices": _b64("i", [i for f in mesh.faces for i in f]),
    }
    if mesh.uvs is not None:
        blob["uvs"] = _b64("f", [c for f in mesh.uvs for uv in f for c in uv])
    if mesh.material_indices is not None:
        blob["material_indices"] = _b64("i", list(mesh.material_indices))
    return blob


def blob_to_mesh(blob: dict) -> MeshArrays:
    if blob.get("schema") != MESH_SCHEMA:
        raise GeometryError(f"unsupported mesh schema {blob.get('schema')!r}")
    pos = _unb64("f", blob["positions"])
    sizes = _unb64("i", blob["face_sizes"])
    idx = _unb64("i", blob["indices"])
    if len(pos) != 3 * blob["vertex_count"] or len(sizes) != blob["face_count"] or sum(sizes) != len(idx):
        raise GeometryError("mesh blob arrays are inconsistent")
    nverts = blob["vertex_count"]
    if idx and (min(idx) < 0 or max(idx) >= nverts):
        raise GeometryError("mesh blob references vertices out of range")
    verts = [tuple(pos[i:i + 3]) for i in range(0, len(pos), 3)]
    faces, uvs = [], None
    o = 0
    for s in sizes:
        if s < 3:
            raise GeometryError("mesh blob contains a face with fewer than three corners")
        faces.append(tuple(idx[o:o + s]))
        o += s
    if "uvs" in blob:
        flat = _unb64("f", blob["uvs"])
        if len(flat) != 2 * len(idx):
            raise GeometryError("mesh blob UV count does not match face corners")
        uvs, o = [], 0
        for s in sizes:
            uvs.append([(flat[2 * (o + k)], flat[2 * (o + k) + 1]) for k in range(s)])
            o += s
    mats = _unb64("i", blob["material_indices"]) if "material_indices" in blob else None
    return MeshArrays(verts, faces, uvs, mats)


def blob_digest(blob: dict) -> str:
    return hashlib.sha256(json.dumps(blob, sort_keys=True).encode()).hexdigest()
