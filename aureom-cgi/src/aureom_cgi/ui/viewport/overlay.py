"""2D overlays drawn with QPainter on top of any viewport backend: view
label, scene-camera output frame with framing guides, gizmo axis labels,
evaluation status, statistics."""
from __future__ import annotations

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QPainter, QPen

from ...core import math3d
from ..theme import C, qc
from .scene_view import gizmo_scale, project


def line_shapes(items, render_aspect: float):
    """World-space line segments for non-mesh objects: list of (a, b, colour)."""
    segs = []

    def col(it, default):
        if it.active:
            return C["cobalt_hi"]
        if it.selected:
            return C["cobalt"]
        return default

    for it in items:
        W = it.world
        def wp(p):
            return (W @ np.array([p[0], p[1], p[2], 1.0]))[:3]
        if it.kind == "light":
            L = it.data
            c = col(it, C["amber_dim"] if L["kind"] != "sun" else C["amber"])
            if L["kind"] == "point":
                r = 0.1
                for plane in range(3):
                    pts = []
                    for k in range(17):
                        a = 2 * math.pi * k / 16
                        v = [0.0, 0.0, 0.0]
                        v[plane], v[(plane + 1) % 3] = r * math.cos(a), r * math.sin(a)
                        pts.append(wp(v))
                    segs += [(pts[i], pts[i + 1], c) for i in range(16)]
            elif L["kind"] == "sun":
                r = 0.12
                pts = [wp((r * math.cos(2 * math.pi * k / 16), r * math.sin(2 * math.pi * k / 16), 0)) for k in range(17)]
                segs += [(pts[i], pts[i + 1], c) for i in range(16)]
                segs.append((wp((0, 0, 0)), wp((0, 0, -1.2)), c))
            elif L["kind"] == "spot":
                d = 0.6
                rr = d * math.tan(math.radians(L["spot_size_deg"]) / 2)
                pts = [wp((rr * math.cos(2 * math.pi * k / 24), rr * math.sin(2 * math.pi * k / 24), -d)) for k in range(25)]
                segs += [(pts[i], pts[i + 1], c) for i in range(24)]
                for k in (0, 6, 12, 18):
                    segs.append((wp((0, 0, 0)), pts[k], c))
            else:
                hx, hy = L["size_x"] / 2, L["size_y"] / 2
                if L["area_shape"] == "square":
                    hy = hx
                if L["area_shape"] in ("disk", "ellipse"):
                    pts = [wp((hx * math.cos(2 * math.pi * k / 24), hy * math.sin(2 * math.pi * k / 24), 0)) for k in range(25)]
                    segs += [(pts[i], pts[i + 1], c) for i in range(24)]
                else:
                    q = [wp((-hx, -hy, 0)), wp((hx, -hy, 0)), wp((hx, hy, 0)), wp((-hx, hy, 0))]
                    segs += [(q[i], q[(i + 1) % 4], c) for i in range(4)]
                segs.append((wp((0, 0, 0)), wp((0, 0, -0.6)), c))
        elif it.kind == "camera":
            cam = it.data
            c = col(it, C["copper"] if cam.get("is_active") else C["text_dim"])
            d = 0.45
            if cam["projection"] == "orthographic":
                s = cam["ortho_scale"] / 2 * 0.25
                hx, hy = (s, s / render_aspect) if render_aspect >= 1 else (s * render_aspect, s)
            else:
                fx, fy = math3d.camera_fov(cam["focal_length_mm"], cam["sensor_width_mm"], cam["sensor_height_mm"],
                                           cam["sensor_fit"], render_aspect)
                hx, hy = d * math.tan(fx / 2), d * math.tan(fy / 2)
            q = [wp((-hx, -hy, -d)), wp((hx, -hy, -d)), wp((hx, hy, -d)), wp((-hx, hy, -d))]
            o = wp((0, 0, 0))
            segs += [(q[i], q[(i + 1) % 4], c) for i in range(4)] + [(o, p, c) for p in q]
            t = [wp((-hx * 0.5, hy * 1.08, -d)), wp((hx * 0.5, hy * 1.08, -d)), wp((0, hy * 1.5, -d))]
            segs += [(t[0], t[1], c), (t[1], t[2], c), (t[2], t[0], c)]
        elif it.kind == "empty":
            s = it.data["size"]
            c = col(it, C["text_dim"])
            for ax in range(3):
                a, b = [0.0, 0.0, 0.0], [0.0, 0.0, 0.0]
                a[ax], b[ax] = -s, s
                segs.append((wp(a), wp(b), c))
        elif it.kind == "mesh" and it.wire_only and it.mesh is not None and len(it.mesh.positions):
            # boolean operands / render-hidden meshes: bounding wire box
            lo, hi = it.mesh.positions.min(0), it.mesh.positions.max(0)
            cs = [wp((x, y, z)) for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])]
            c = col(it, C["text_muted"])
            for i, j in ((0, 1), (2, 3), (4, 5), (6, 7), (0, 2), (1, 3), (4, 6), (5, 7), (0, 4), (1, 5), (2, 6), (3, 7)):
                segs.append((cs[i], cs[j], c))
    return segs


def grid_segments(distance: float, ortho_top: bool = False):
    import math as _m
    base = 10 ** _m.floor(_m.log10(max(distance, 0.05) / 2.0))
    n = 40
    segs = []
    for i in range(-n, n + 1):
        v = i * base
        major = i % 10 == 0
        cx = C["axis_x"] if i == 0 else ("#3b3f46" if major else "#2a2d33")
        cy = C["axis_y"] if i == 0 else ("#3b3f46" if major else "#2a2d33")
        segs.append(((-n * base, v, 0.0), (n * base, v, 0.0), cx))
        segs.append(((v, -n * base, 0.0), (v, n * base, 0.0), cy))
    return segs, base


def paint_overlay(vp, p: QPainter, view, proj, frame_rect, items, extra_lines: list[str]):
    w, h = vp.width(), vp.height()
    p.setRenderHint(QPainter.Antialiasing)
    # scene-camera output frame, passepartout and guides
    if frame_rect is not None:
        x0, y0, x1, y1 = frame_rect
        r = QRectF((x0 + 1) / 2 * w, (1 - y1) / 2 * h, (x1 - x0) / 2 * w, (y1 - y0) / 2 * h)
        shade = QColor(0, 0, 0, 120)
        p.fillRect(QRectF(0, 0, w, r.top()), shade)
        p.fillRect(QRectF(0, r.bottom(), w, h - r.bottom()), shade)
        p.fillRect(QRectF(0, r.top(), r.left(), r.height()), shade)
        p.fillRect(QRectF(r.right(), r.top(), w - r.right(), r.height()), shade)
        p.setPen(QPen(qc("copper"), 1.2))
        p.drawRect(r)
        cam = vp.session.doc.objects[vp.session.doc.active_camera_id].camera
        g = cam["guides"]
        p.setPen(QPen(QColor(236, 230, 217, 90), 1, Qt.DashLine))
        if g.get("thirds"):
            for k in (1, 2):
                p.drawLine(QPointF(r.left() + r.width() * k / 3, r.top()), QPointF(r.left() + r.width() * k / 3, r.bottom()))
                p.drawLine(QPointF(r.left(), r.top() + r.height() * k / 3), QPointF(r.right(), r.top() + r.height() * k / 3))
        for key, frac in (("action_safe", 0.035), ("title_safe", 0.10)):
            if g.get(key):
                p.drawRect(r.adjusted(r.width() * frac, r.height() * frac, -r.width() * frac, -r.height() * frac))
        if g.get("center"):
            c = r.center()
            p.drawLine(QPointF(c.x() - 10, c.y()), QPointF(c.x() + 10, c.y()))
            p.drawLine(QPointF(c.x(), c.y() - 10), QPointF(c.x(), c.y() + 10))
        res = vp.session.doc.render
        p.setPen(qc("text_dim"))
        p.drawText(QPointF(r.left() + 4, r.bottom() + 15),
                   f"Output {res['resolution_x']}×{res['resolution_y']} · {res['percentage']}%")
    # gizmo labels
    g = vp.gizmo_axes_screen(view, proj) if not vp.camera_view else None
    if g is not None:
        f = QFont(p.font())
        f.setBold(True)
        p.setFont(f)
        for name, (a, b) in g[2].items():
            p.setPen(QColor(C[f"axis_{name}"]).lighter(140 if vp._hover_axis == name else 110))
            p.drawText(QPointF(b[0] + 4, b[1] + 4), name.upper())
        p.setFont(vp.font())
    # labels
    p.setPen(qc("text"))
    f = QFont(vp.font())
    f.setPointSizeF(9.5)
    p.setFont(f)
    y = 18
    for i, line in enumerate([vp.view_description()] + extra_lines):
        p.setPen(qc("text") if i == 0 else qc("text_dim"))
        p.drawText(QPointF(10, y), line)
        y += 16
    sel = vp.session.selection
    tri = sum(len(it.mesh.positions) // 3 for it in items if it.kind == "mesh" and it.mesh is not None)
    stats = f"{len(items)} visible · {tri:,} tris · frame {vp.session.current_frame} · {vp.measured_fps:4.0f} fps drawn"
    p.setPen(qc("text_muted"))
    p.drawText(QPointF(10, h - 10), stats)
    if sel.active and sel.active in vp.session.doc.objects:
        nm = vp.session.doc.objects[sel.active].name
        p.setPen(qc("cobalt_hi"))
        fm = p.fontMetrics()
        p.drawText(QPointF(w - fm.horizontalAdvance(nm) - 10, 18), nm)
