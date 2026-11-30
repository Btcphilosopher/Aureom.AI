"""Backend-independent viewport model: navigation camera, draw list, picking,
camera framing and gizmo maths (numpy)."""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import numpy as np

from ...core import math3d
from ...core.scene import Document

LINEAR_DEFAULT = (0.6, 0.6, 0.62)


def np_mat(m) -> np.ndarray:
    return np.asarray(m, dtype=np.float64)


def look_at(eye, target, up=(0.0, 0.0, 1.0)) -> np.ndarray:
    eye, target, up = (np.asarray(v, float) for v in (eye, target, up))
    f = target - eye
    f /= max(np.linalg.norm(f), 1e-12)
    s = np.cross(f, up)
    if np.linalg.norm(s) < 1e-9:
        s = np.cross(f, (0.0, 1.0, 0.0))
    s /= np.linalg.norm(s)
    u = np.cross(s, f)
    m = np.eye(4)
    m[0, :3], m[1, :3], m[2, :3] = s, u, -f
    m[:3, 3] = -m[:3, :3] @ eye
    return m


def perspective_extents(tx: float, ty: float, near: float, far: float, cx: float = 0.0, cy: float = 0.0) -> np.ndarray:
    """Projection from half-extents at unit distance (tan of half angles), with
    optional off-centre shift (in the same units)."""
    return np.array([[1 / tx, 0, cx / tx, 0], [0, 1 / ty, cy / ty, 0],
                     [0, 0, (far + near) / (near - far), 2 * far * near / (near - far)], [0, 0, -1, 0]], float)


def ortho_extents(hx: float, hy: float, near: float, far: float) -> np.ndarray:
    return np.array([[1 / hx, 0, 0, 0], [0, 1 / hy, 0, 0],
                     [0, 0, -2 / (far - near), -(far + near) / (far - near)], [0, 0, 0, 1]], float)


@dataclass
class ViewCamera:
    """Display navigation state. Never part of the document and never undoable;
    scene cameras are separate document entities."""
    target: list = field(default_factory=lambda: [0.0, 0.0, 0.3])
    distance: float = 4.5
    yaw: float = 32.0
    pitch: float = 22.0
    fov_y_deg: float = 38.0
    ortho: bool = False

    def eye(self):
        return math3d.orbit_position(self.target, self.distance, self.yaw, self.pitch)

    def view(self) -> np.ndarray:
        up = (0.0, 0.0, 1.0) if abs(self.pitch) < 89.5 else (0.0, 1.0, 0.0)
        return look_at(self.eye(), self.target, up)

    def projection(self, aspect: float) -> np.ndarray:
        near, far = max(0.005, self.distance * 0.002), self.distance * 200 + 100
        ty = math.tan(math.radians(self.fov_y_deg) / 2)
        if self.ortho:
            hy = ty * self.distance
            return ortho_extents(hy * aspect, hy, -far, far)
        return perspective_extents(ty * aspect, ty, near, far)

    def orbit(self, dx: float, dy: float):
        self.yaw = (self.yaw - dx * 0.4) % 360.0
        self.pitch = max(-89.9, min(89.9, self.pitch + dy * 0.4))

    def pan(self, dx: float, dy: float, height_px: int):
        scale = 2 * self.distance * math.tan(math.radians(self.fov_y_deg) / 2) / max(1, height_px)
        v = self.view()
        right, up = v[0, :3], v[1, :3]
        self.target = list(np.asarray(self.target) - right * dx * scale + up * dy * scale)

    def zoom(self, steps: float):
        self.distance = float(max(0.05, min(5000.0, self.distance * (0.88 ** steps))))

    def frame_bounds(self, lo, hi):
        lo, hi = np.asarray(lo, float), np.asarray(hi, float)
        self.target = list((lo + hi) / 2)
        radius = max(0.05, float(np.linalg.norm(hi - lo)) / 2)
        self.distance = radius / math.sin(math.radians(self.fov_y_deg) / 2) * 1.1

    def set_named(self, name: str):
        presets = {"front": (0.0, 0.0), "back": (180.0, 0.0), "right": (90.0, 0.0), "left": (-90.0, 0.0),
                   "top": (0.0, 89.9), "bottom": (0.0, -89.9)}
        self.yaw, self.pitch = presets[name]

    def euler(self):
        return math3d.look_at_rotation(self.eye(), self.target)


@dataclass
class DrawItem:
    oid: str
    name: str
    kind: str                     # mesh | light | camera | empty
    world: np.ndarray
    mesh: object = None
    status: str = "exact"
    color: tuple = LINEAR_DEFAULT
    metallic: float = 0.0
    roughness: float = 0.5
    emission: tuple = (0.0, 0.0, 0.0)
    alpha: float = 1.0
    selected: bool = False
    active: bool = False
    wire_only: bool = False
    data: dict | None = None
    missing_texture: bool = False


_TEX_AVG: dict = {}


def texture_average_linear(path: str) -> tuple | None:
    """Average colour of a texture (scene-linear), used to tint textured
    materials in the interactive viewport, which does not sample textures."""
    import os
    try:
        st = os.stat(path)
    except OSError:
        return None
    key = (path, st.st_mtime_ns, st.st_size)
    if key not in _TEX_AVG:
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QColor, QImage
        img = QImage(path)
        if img.isNull():
            _TEX_AVG[key] = None
        else:
            c = QColor(img.scaled(1, 1, Qt.IgnoreAspectRatio, Qt.SmoothTransformation).pixel(0, 0))
            from ...core.imageio import srgb_to_linear
            _TEX_AVG[key] = tuple(srgb_to_linear(v) for v in (c.redF(), c.greenF(), c.blueF()))
    return _TEX_AVG[key]


def build_draw_list(session, frame: int) -> list[DrawItem]:
    doc: Document = session.doc
    over = doc.animated_values(frame) if doc.tracks else {}
    sel, active = set(session.selection.ids), session.selection.active
    hidden_colls = {cid for cid, c in doc.collections.items() if not c.visible}
    missing = session.missing_asset_ids()
    items = []
    for oid, o in doc.objects.items():
        if not o.visible or (o.collection_ids and all(c in hidden_colls for c in o.collection_ids)):
            continue
        try:
            world = np_mat(doc.world_matrix(oid, over))
        except Exception:
            continue
        it = DrawItem(oid, o.name, o.type, world, selected=oid in sel, active=oid == active)
        if o.type == "mesh":
            it.mesh, it.status = session.sync.mesh_for(oid, frame)
            it.wire_only = not o.render_visible
            mid = next((m for m in o.mesh.material_slots if m), None)
            if mid and mid in doc.materials:
                m = doc.materials[mid].values
                g = lambda k: over.get((mid, f"material.{k}"), m[k])
                it.color = tuple(g("base_color"))
                tex = m.get("base_color_texture")
                if tex and tex in doc.assets and tex not in missing:
                    from ...engine.snapshot import resolve_asset_path
                    p = resolve_asset_path(doc.assets[tex].path, session.project_root)
                    avg = texture_average_linear(str(p)) if p else None
                    if avg:
                        it.color = tuple(a * b for a, b in zip(it.color, avg))
                it.metallic, it.roughness = float(g("metallic")), float(g("roughness"))
                es = float(g("emission_strength"))
                it.emission = tuple(c * min(es, 4.0) / 4.0 for c in g("emission_color"))
                it.alpha = 0.35 if m["transmission"] > 0.5 else float(m["alpha"])
                it.missing_texture = any(m.get(s) in missing for s in ("base_color_texture", "emission_texture",
                                                                       "roughness_texture", "metallic_texture",
                                                                       "normal_texture") if m.get(s))
        elif o.type == "light":
            L = dict(o.light)
            for k in ("power", "color", "spot_size_deg"):
                L[k] = over.get((oid, f"light.{k}"), L[k])
            it.data = L
            it.color = tuple(L["color"])
        elif o.type == "camera":
            it.data = dict(o.camera)
            it.data["focal_length_mm"] = over.get((oid, "camera.focal_length_mm"), it.data["focal_length_mm"])
            it.data["is_active"] = oid == doc.active_camera_id
        else:
            it.data = {"size": o.empty_size}
        items.append(it)
    return items


def camera_projection(cam: dict, render_aspect: float, view_aspect: float, margin: float = 0.92):
    """Projection showing a scene camera's frame inside the viewport, and the
    frame rectangle in NDC (x0, y0, x1, y1)."""
    near, far = cam["clip_start"], cam["clip_end"]
    if cam["projection"] == "orthographic":
        s = cam["ortho_scale"] / 2
        fx, fy = (s, s / render_aspect) if render_aspect >= 1 else (s * render_aspect, s)
    else:
        fov_x, fov_y = math3d.camera_fov(cam["focal_length_mm"], cam["sensor_width_mm"], cam["sensor_height_mm"],
                                         cam["sensor_fit"], render_aspect)
        fx, fy = math.tan(fov_x / 2), math.tan(fov_y / 2)
    if fx / fy > view_aspect:
        vx = fx / margin
        vy = vx / view_aspect
    else:
        vy = fy / margin
        vx = vy * view_aspect
    proj = ortho_extents(vx, vy, near, far) if cam["projection"] == "orthographic" else perspective_extents(vx, vy, near, far)
    return proj, (-fx / vx, -fy / vy, fx / vx, fy / vy)


# ------------------------------------------------------------------ picking
def screen_ray(px: float, py: float, w: int, h: int, view: np.ndarray, proj: np.ndarray):
    ndc = np.array([2 * px / w - 1, 1 - 2 * py / h])
    inv = np.linalg.inv(proj @ view)
    p0 = inv @ np.array([ndc[0], ndc[1], -1.0, 1.0])
    p1 = inv @ np.array([ndc[0], ndc[1], 1.0, 1.0])
    p0, p1 = p0[:3] / p0[3], p1[:3] / p1[3]
    d = p1 - p0
    return p0, d / np.linalg.norm(d)


def ray_triangles(origin, direction, tris: np.ndarray) -> float | None:
    """Möller–Trumbore against (T,3,3) world-space triangles; nearest t."""
    if len(tris) == 0:
        return None
    v0, v1, v2 = tris[:, 0], tris[:, 1], tris[:, 2]
    e1, e2 = v1 - v0, v2 - v0
    p = np.cross(direction, e2)
    det = np.einsum("ij,ij->i", e1, p)
    ok = np.abs(det) > 1e-12
    inv = np.where(ok, 1.0 / np.where(ok, det, 1.0), 0.0)
    s = origin - v0
    u = np.einsum("ij,ij->i", s, p) * inv
    q = np.cross(s, e1)
    v = (q @ direction) * inv
    t = np.einsum("ij,ij->i", e2, q) * inv
    hit = ok & (u >= 0) & (v >= 0) & (u + v <= 1) & (t > 1e-6)
    return float(t[hit].min()) if hit.any() else None


def project(point, view, proj, w, h):
    p = proj @ view @ np.array([point[0], point[1], point[2], 1.0])
    if p[3] <= 1e-9:
        return None
    n = p[:3] / p[3]
    return ((n[0] + 1) * 0.5 * w, (1 - n[1]) * 0.5 * h, n[2])


def pick(items: list[DrawItem], px, py, w, h, view, proj) -> str | None:
    origin, d = screen_ray(px, py, w, h, view, proj)
    best, best_t = None, math.inf
    for it in items:
        if it.kind == "mesh" and it.mesh is not None and len(it.mesh.positions):
            pos = it.mesh.positions.astype(np.float64)
            wp = pos @ it.world[:3, :3].T + it.world[:3, 3]
            t = ray_triangles(origin, d, wp.reshape(-1, 3, 3))
            if t is not None and t < best_t:
                best, best_t = it.oid, t
    for it in items:
        if it.kind != "mesh":
            s = project(it.world[:3, 3], view, proj, w, h)
            if s is not None and math.hypot(s[0] - px, s[1] - py) < 14:
                depth = float(np.linalg.norm(it.world[:3, 3] - origin))
                if best is None or depth < best_t + 0.5:
                    return it.oid
    return best


# ------------------------------------------------------------------ gizmo
AXES = {"x": np.array([1.0, 0, 0]), "y": np.array([0, 1.0, 0]), "z": np.array([0, 0, 1.0])}


def gizmo_scale(center, view, proj, h) -> float:
    """World length that appears ~90 px long at ``center``."""
    c = view @ np.array([*center, 1.0])
    depth = max(1e-3, -c[2])
    if proj[3, 3] == 1.0:                      # orthographic
        return 90.0 * 2 / (proj[1, 1] * h)
    return 90.0 * 2 * depth / (proj[1, 1] * h)


def closest_param_on_axis(origin, direction, center, axis) -> float:
    """Parameter s on the line center + s·axis closest to the ray."""
    w0 = center - origin
    a, b, c = axis @ axis, axis @ direction, direction @ direction
    d, e = axis @ w0, direction @ w0
    denom = a * c - b * b
    if abs(denom) < 1e-9:
        return 0.0
    return (b * e - c * d) / denom


def segment_distance(px, py, a, b) -> float:
    ax, ay = a
    bx, by = b
    dx, dy = bx - ax, by - ay
    L = dx * dx + dy * dy
    t = 0.0 if L == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / L))
    return math.hypot(px - (ax + t * dx), py - (ay + t * dy))
