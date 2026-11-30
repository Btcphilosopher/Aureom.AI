"""QPainter software viewport — fallback when no OpenGL 3.3 context exists
(remote desktops, Qt's offscreen platform). Same interaction as the GL
backend; flat-shaded painter's-algorithm drawing, so very dense scenes are
slower and intersecting surfaces may sort imperfectly."""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QBrush, QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..theme import C, qc
from .base import ViewportBase
from .overlay import grid_segments, line_shapes, paint_overlay

MAX_TRIANGLES = 60_000
LIGHT = np.array([0.55, -0.6, 0.75]) / np.linalg.norm([0.55, -0.6, 0.75])


def _to_srgb(c):
    c = np.clip(c, 0.0, None)
    return np.where(c <= 0.0031308, c * 12.92, 1.055 * np.power(c, 1 / 2.4) - 0.055)


class SoftwareViewport(ViewportBase, QWidget):
    backend_name = "software"

    def __init__(self, session, host, parent=None):
        super().__init__(parent)
        self._vp_init(session, host)
        self.setAttribute(Qt.WA_OpaquePaintEvent)
        self.truncated = False

    def _project(self, pts, mvp, w, h):
        hom = np.c_[pts, np.ones(len(pts))] @ mvp.T
        wv = hom[:, 3:4]
        ok = wv[:, 0] > 1e-6
        ndc = hom[:, :3] / np.where(np.abs(wv) < 1e-9, 1e-9, wv)
        sx = (ndc[:, 0] + 1) * 0.5 * w
        sy = (1 - ndc[:, 1]) * 0.5 * h
        return np.c_[sx, sy], ndc[:, 2], ok

    def paintEvent(self, ev):
        self.tick_fps()
        self.rebuild()
        w, h = self.width(), self.height()
        view, proj, frame = self.matrices()
        mvp = proj @ view
        eye = np.linalg.inv(view)[:3, 3]
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(27, 28, 31))
        p.setRenderHint(QPainter.Antialiasing, True)
        segs, _ = grid_segments(self.cam.distance)
        r = self.session.doc.render
        segs += line_shapes(self.items, r["resolution_x"] / r["resolution_y"])
        self._draw_segments(p, segs, mvp, w, h)
        tris, cols, depths, owners = [], [], [], []
        budget = MAX_TRIANGLES
        self.truncated = False
        for it in self.items:
            if it.kind != "mesh" or it.mesh is None or it.wire_only or not len(it.mesh.positions):
                continue
            pos = it.mesh.positions.astype(np.float64)
            n = len(pos) // 3
            if n > budget:
                self.truncated = True
                continue
            budget -= n
            wp = pos @ it.world[:3, :3].T + it.world[:3, 3]
            t = wp.reshape(-1, 3, 3)
            fn = np.cross(t[:, 1] - t[:, 0], t[:, 2] - t[:, 0])
            fn /= np.maximum(np.linalg.norm(fn, axis=1, keepdims=True), 1e-12)
            cen = t.mean(1)
            facing = np.einsum("ij,ij->i", fn, eye - cen) > 0
            if it.alpha >= 1.0:
                t, fn, cen = t[facing], fn[facing], cen[facing]
            else:
                fn = np.where(facing[:, None], fn, -fn)
            base = np.array(it.color, float)
            if it.missing_texture:
                base = np.array([1.0, 0.0, 1.0])
            lam = np.clip(fn @ LIGHT, 0, 1)[:, None]
            hemi = (0.5 + 0.5 * fn[:, 2])[:, None]
            col = base * (0.12 + 0.18 * hemi + 0.85 * lam) * (1 - 0.5 * it.metallic) + np.array(it.emission)
            col = (_to_srgb(col) * 255).clip(0, 255)
            scr, z, ok = self._project(t.reshape(-1, 3), mvp, w, h)
            ok3 = ok.reshape(-1, 3).all(1)
            d = np.linalg.norm(cen - eye, axis=1)
            for i in np.nonzero(ok3)[0]:
                tris.append(scr[3 * i:3 * i + 3])
                cols.append((*col[i], 255 * it.alpha))
                depths.append(d[i])
                owners.append(it)
        order = np.argsort(-np.asarray(depths)) if depths else []
        p.setPen(Qt.NoPen)
        for i in order:
            c = cols[i]
            p.setBrush(QBrush(QColor(int(c[0]), int(c[1]), int(c[2]), int(c[3]))))
            poly = QPolygonF([QPointF(x, y) for x, y in tris[i]])
            p.drawPolygon(poly)
            it = owners[i]
            if it.selected:
                p.setPen(QPen(qc("cobalt_hi" if it.active else "cobalt", 150), 0.8))
                p.drawPolygon(poly)
                p.setPen(Qt.NoPen)
        g = self.gizmo_axes_screen(view, proj) if not self.camera_view else None
        if g is not None:
            for name, (a, b) in g[2].items():
                p.setPen(QPen(QColor(C[f"axis_{name}"]) if self._hover_axis != name else QColor("white"), 2.2))
                p.drawLine(QPointF(*a), QPointF(*b))
        lines = ["Software viewport (OpenGL unavailable) · interactive, flat shaded"]
        if self.truncated:
            lines.append(f"Some dense objects skipped (>{MAX_TRIANGLES:,} triangles) — use the OpenGL viewport")
        pending = [it.name for it in self.items if it.status == "evaluating"]
        if pending:
            lines.append(f"Evaluating modifiers in engine: {', '.join(pending[:3])} (showing base mesh)")
        if any(it.missing_texture for it in self.items):
            lines.append("Missing textures shown in magenta")
        paint_overlay(self, p, view, proj, frame, self.items, lines)
        p.end()

    def _draw_segments(self, p, segs, mvp, w, h):
        if not segs:
            return
        pts = np.array([s[0] for s in segs] + [s[1] for s in segs], float)
        scr, _, ok = self._project(pts, mvp, w, h)
        n = len(segs)
        for i, (_, _, col) in enumerate(segs):
            if ok[i] and ok[i + n]:
                p.setPen(QPen(QColor(col), 1.0))
                p.drawLine(QPointF(*scr[i]), QPointF(*scr[i + n]))
