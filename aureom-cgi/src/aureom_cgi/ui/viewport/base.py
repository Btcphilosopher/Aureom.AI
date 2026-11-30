"""Viewport interaction shared by all backends (mixin).

Navigation (display only, never undoable): MMB/RMB drag orbit, Shift+drag
pan, wheel/Ctrl+drag zoom, Alt+LMB orbit for trackpads; F frame selected,
Home frame all, numpad 1/3/7 views, 5 ortho, 0 look through scene camera.

Manipulation (undoable, one history entry per gesture):
* Move gizmo — drag an axis arrow of the active object.
* Modal G (move), R (rotate), S (scale): X/Y/Z constrain to a world axis, Ctrl
  toggles snapping, LMB/Enter confirms, RMB/Esc cancels (restores the state).
"""
from __future__ import annotations

import math
import time

import numpy as np
from PySide6.QtCore import QPointF, Qt

from ...core import math3d
from ...core.scene import SceneError, Transform
from .scene_view import (AXES, ViewCamera, build_draw_list, camera_projection, closest_param_on_axis, gizmo_scale,
                         np_mat, pick, project, screen_ray, segment_distance)


class ViewportBase:
    """Must come *before* the Qt widget class in the bases
    (``class X(ViewportBase, QWidget)``) so these event handlers override
    Qt's defaults in the method resolution order."""
    backend_name = "viewport"

    def _vp_init(self, session, host):
        self.session = session
        self.host = host                     # MainWindow-like: transform settings, status messages
        self.cam = ViewCamera()
        self.camera_view = False             # looking through the scene camera
        self.show_guides = True
        self.items = []
        self._press = None
        self._nav = None
        self._modal = None
        self._gizmo_drag = None
        self._hover_axis = None
        self._frame_times = []
        self.measured_fps = 0.0
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.StrongFocus)
        self.setMinimumSize(320, 240)

    # ------------------------------------------------------------ data
    def rebuild(self):
        self.items = build_draw_list(self.session, self.session.current_frame)

    def matrices(self):
        w, h = max(1, self.width()), max(1, self.height())
        aspect = w / h
        doc = self.session.doc
        cam_id = doc.active_camera_id
        if self.camera_view and cam_id in doc.objects:
            over = doc.animated_values(self.session.current_frame) if doc.tracks else {}
            cam = dict(doc.objects[cam_id].camera)
            cam["focal_length_mm"] = over.get((cam_id, "camera.focal_length_mm"), cam["focal_length_mm"])
            r = doc.render
            proj, frame = camera_projection(cam, r["resolution_x"] / r["resolution_y"], aspect)
            view = np_mat(math3d.view_matrix_from_world(doc.world_matrix(cam_id, over)))
            return view, proj, frame
        return self.cam.view(), self.cam.projection(aspect), None

    def tick_fps(self):
        now = time.perf_counter()
        self._frame_times.append(now)
        self._frame_times = [t for t in self._frame_times if now - t < 1.0]
        if len(self._frame_times) > 1:
            self.measured_fps = (len(self._frame_times) - 1) / (self._frame_times[-1] - self._frame_times[0])

    # ------------------------------------------------------------ helpers
    def _sel_roots(self):
        doc = self.session.doc
        ids = [i for i in self.session.selection.ids if i in doc.objects]
        roots = self.session.editor._roots(ids) if ids else []
        locked = [doc.objects[i].name for i in roots if doc.objects[i].locked]
        return [i for i in roots if not doc.objects[i].locked], locked

    def _snap_on(self, mods) -> bool:
        snap = self.host.snap_enabled()
        return (not snap) if (mods & Qt.ControlModifier) else snap

    def _status(self, text: str):
        self.host.viewport_status(text)

    def frame_selected(self, all_objects: bool = False):
        pts = []
        sel = set(self.session.selection.ids)
        for it in self.items:
            if not all_objects and sel and it.oid not in sel:
                continue
            if it.mesh is not None and len(it.mesh.positions):
                b = it.mesh.positions.astype(float)
                lo, hi = b.min(0), b.max(0)
                corners = np.array([[x, y, z] for x in (lo[0], hi[0]) for y in (lo[1], hi[1]) for z in (lo[2], hi[2])])
                pts.append(corners @ it.world[:3, :3].T + it.world[:3, 3])
            else:
                pts.append(it.world[:3, 3][None, :] + np.array([[0.3, 0.3, 0.3], [-0.3, -0.3, -0.3]]))
        if not pts:
            pts = [np.array([[-1, -1, 0], [1, 1, 1]], float)]
        allp = np.vstack(pts)
        self.camera_view = False
        self.cam.frame_bounds(allp.min(0), allp.max(0))
        self.update()

    def gizmo_center(self):
        a = self.session.selection.active
        if not a or a not in self.session.doc.objects or self.session.doc.objects[a].locked:
            return None
        for it in self.items:
            if it.oid == a:
                return it.world[:3, 3].copy()
        return None

    def gizmo_axes_screen(self, view, proj):
        c = self.gizmo_center()
        if c is None:
            return None
        w, h = self.width(), self.height()
        L = gizmo_scale(c, view, proj, h)
        c2 = project(c, view, proj, w, h)
        if c2 is None:
            return None
        out = {}
        for name, ax in AXES.items():
            e = project(c + ax * L, view, proj, w, h)
            if e is not None:
                out[name] = ((c2[0], c2[1]), (e[0], e[1]))
        return c, L, out

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, ev):
        self.setFocus()
        pos = ev.position()
        b, mods = ev.button(), ev.modifiers()
        if self._modal is not None:
            if b == Qt.LeftButton:
                self._end_modal(confirm=True)
            elif b == Qt.RightButton:
                self._end_modal(confirm=False)
            return
        if b == Qt.LeftButton and not (mods & Qt.AltModifier):
            hit = self._gizmo_hit(pos)
            if hit:
                self._start_gizmo(hit, pos)
                return
            self._press = (pos, mods)
            return
        if b in (Qt.MiddleButton, Qt.RightButton) or (b == Qt.LeftButton and mods & Qt.AltModifier):
            mode = "pan" if mods & Qt.ShiftModifier else "zoom" if mods & Qt.ControlModifier else "orbit"
            self._nav = (mode, pos, b)
            self._nav_moved = False

    def mouseMoveEvent(self, ev):
        pos = ev.position()
        if self._modal is not None:
            self._update_modal(pos, ev.modifiers())
            return
        if self._gizmo_drag is not None:
            self._update_gizmo(pos, ev.modifiers())
            return
        if self._nav is not None:
            mode, last, b = self._nav
            dx, dy = pos.x() - last.x(), pos.y() - last.y()
            if abs(dx) + abs(dy) > 0:
                self._nav_moved = True
            if self.camera_view:
                self.camera_view = False      # navigating leaves the scene camera untouched
            if mode == "orbit":
                self.cam.orbit(dx, dy)
            elif mode == "pan":
                self.cam.pan(dx, dy, self.height())
            else:
                self.cam.zoom(-dy / 20.0)
            self._nav = (mode, pos, b)
            self.update()
            return
        axis = self._gizmo_hit(pos)
        if axis != self._hover_axis:
            self._hover_axis = axis
            self.update()

    def mouseReleaseEvent(self, ev):
        if self._gizmo_drag is not None and ev.button() == Qt.LeftButton:
            self.session.history.end_gesture()
            self._gizmo_drag = None
            self._status("")
            self.host.after_edit()
            return
        if self._nav is not None and ev.button() == self._nav[2]:
            self._nav = None
            return
        if self._press is not None and ev.button() == Qt.LeftButton:
            p0, mods = self._press
            self._press = None
            if (ev.position() - p0).manhattanLength() > 4:
                return
            view, proj, _ = self.matrices()
            oid = pick(self.items, p0.x(), p0.y(), self.width(), self.height(), view, proj)
            sel = self.session.selection
            if mods & Qt.ShiftModifier:
                ids = list(sel.ids)
                if oid in ids:
                    ids.remove(oid)
                    sel.set(ids, ids[-1] if ids else None)
                elif oid:
                    sel.set(ids + [oid], oid)
            else:
                sel.set([oid] if oid else [], oid)

    def wheelEvent(self, ev):
        if self.camera_view:
            self.camera_view = False
        self.cam.zoom(ev.angleDelta().y() / 120.0)
        self.update()

    # ------------------------------------------------------------ gizmo
    def _gizmo_hit(self, pos):
        if self.camera_view:
            return None
        view, proj, _ = self.matrices()
        g = self.gizmo_axes_screen(view, proj)
        if g is None:
            return None
        best, bd = None, 9.0
        for name, (a, b) in g[2].items():
            d = segment_distance(pos.x(), pos.y(), a, b)
            if d < bd:
                best, bd = name, d
        return best

    def _start_gizmo(self, axis, pos):
        roots, _ = self._sel_roots()
        if not roots:
            return
        view, proj, _ = self.matrices()
        c = self.gizmo_center()
        o, d = screen_ray(pos.x(), pos.y(), self.width(), self.height(), view, proj)
        s0 = closest_param_on_axis(o, d, c, AXES[axis])
        starts = {oid: np.array(self.session.editor.world_location(oid)) for oid in roots}
        self.session.history.begin_gesture(f"Move along {axis.upper()}")
        self._gizmo_drag = {"axis": axis, "s0": s0, "center": c, "starts": starts}

    def _update_gizmo(self, pos, mods):
        g = self._gizmo_drag
        view, proj, _ = self.matrices()
        o, d = screen_ray(pos.x(), pos.y(), self.width(), self.height(), view, proj)
        s = closest_param_on_axis(o, d, g["center"], AXES[g["axis"]]) - g["s0"]
        step = self.host.snap_step() if self._snap_on(mods) else None
        if step:
            s = round(s / step) * step
        try:
            for oid, p0 in g["starts"].items():
                self.session.editor.set_world_location(oid, list(p0 + AXES[g["axis"]] * s))
        except SceneError as e:
            self._status(str(e))
            return
        self._status(f"Move {g['axis'].upper()}: {s:+.3f} m" + ("  · snapping" if step else ""))

    # ------------------------------------------------------------ modal transforms
    def start_modal(self, kind: str):
        if self._modal is not None or self._gizmo_drag is not None:
            return
        roots, locked = self._sel_roots()
        if not roots:
            self._status("Nothing to transform" + (f" — locked: {', '.join(locked)}" if locked else ""))
            return
        doc = self.session.doc
        pivot_mode = self.host.pivot_mode()
        starts = {oid: np_mat(doc.world_matrix(oid)) for oid in roots}
        pts = np.array([m[:3, 3] for m in starts.values()])
        if pivot_mode == "world_origin":
            pivot = np.zeros(3)
        elif pivot_mode == "active" and self.session.selection.active in starts:
            pivot = starts[self.session.selection.active][:3, 3]
        else:
            pivot = pts.mean(0)
        cur = self.mapFromGlobal(self.cursor().pos())
        label = {"move": "Move", "rotate": "Rotate", "scale": "Scale"}[kind]
        self.session.history.begin_gesture(label)
        self._modal = {"kind": kind, "starts": starts, "pivot": pivot, "pivot_mode": pivot_mode,
                       "mouse0": QPointF(cur), "axis": None, "locked": locked}
        self._update_modal(QPointF(cur), Qt.NoModifier)

    def _end_modal(self, confirm: bool):
        if self._modal is None:
            return
        self._modal = None
        if confirm:
            self.session.history.end_gesture()
            self._status("")
        else:
            self.session.history.cancel_gesture()
            self._status("Transform cancelled")
        self.host.after_edit()
        self.update()

    def _update_modal(self, pos, mods):
        m = self._modal
        view, proj, _ = self.matrices()
        w, h = self.width(), self.height()
        ed = self.session.editor
        pv = project(m["pivot"], view, proj, w, h) or (w / 2, h / 2, 0)
        snap = self._snap_on(mods)
        patches = []
        axis = m["axis"]
        try:
            if m["kind"] == "move":
                o0, d0 = screen_ray(m["mouse0"].x(), m["mouse0"].y(), w, h, view, proj)
                o1, d1 = screen_ray(pos.x(), pos.y(), w, h, view, proj)
                if axis:
                    delta = AXES[axis] * (closest_param_on_axis(o1, d1, m["pivot"], AXES[axis]) -
                                          closest_param_on_axis(o0, d0, m["pivot"], AXES[axis]))
                else:
                    n = -view[2, :3]                         # view plane through the pivot
                    def hitp(o, d):
                        den = d @ n
                        return o + d * (((m["pivot"] - o) @ n) / den) if abs(den) > 1e-9 else m["pivot"]
                    delta = hitp(o1, d1) - hitp(o0, d0)
                step = self.host.snap_step() if snap else None
                if step:
                    delta = np.round(delta / step) * step
                for oid, W in m["starts"].items():
                    M = W.copy()
                    M[:3, 3] += delta
                    patches.append(ed.set_world_matrix_patch(oid, M.tolist()))
                text = f"Move{(' ' + axis.upper()) if axis else ''}: ({delta[0]:+.3f}, {delta[1]:+.3f}, {delta[2]:+.3f}) m"
            elif m["kind"] == "rotate":
                a0 = math.atan2(m["mouse0"].y() - pv[1], m["mouse0"].x() - pv[0])
                a1 = math.atan2(pos.y() - pv[1], pos.x() - pv[0])
                ang = -math.degrees(a1 - a0)
                if snap:
                    ang = round(ang / self.host.rotation_snap()) * self.host.rotation_snap()
                ax = AXES[axis] if axis else view[2, :3]          # default: the view axis
                ax = ax / np.linalg.norm(ax)
                R = _axis_angle(ax, math.radians(ang))
                for oid, W in m["starts"].items():
                    c = W[:3, 3] if m["pivot_mode"] == "individual" else m["pivot"]
                    T = np.eye(4); T[:3, 3] = c
                    Ti = np.eye(4); Ti[:3, 3] = -c
                    R4 = np.eye(4); R4[:3, :3] = R
                    patches.append(ed.set_world_matrix_patch(oid, (T @ R4 @ Ti @ W).tolist()))
                text = f"Rotate{(' ' + axis.upper()) if axis else ' (view axis)'}: {ang:+.1f}°"
            else:
                d0 = math.hypot(m["mouse0"].x() - pv[0], m["mouse0"].y() - pv[1]) or 1.0
                f = math.hypot(pos.x() - pv[0], pos.y() - pv[1]) / d0
                if snap:
                    f = max(0.1, round(f * 10) / 10)
                f = max(f, 1e-3)
                fv = np.ones(3)
                if axis:
                    fv[["x", "y", "z"].index(axis)] = f
                else:
                    fv[:] = f
                S = np.diag([*fv, 1.0])
                for oid, W in m["starts"].items():
                    c = W[:3, 3] if m["pivot_mode"] == "individual" else m["pivot"]
                    T = np.eye(4); T[:3, 3] = c
                    Ti = np.eye(4); Ti[:3, 3] = -c
                    patches.append(ed.set_world_matrix_patch(oid, (T @ S @ Ti @ W).tolist()))
                text = f"Scale{(' ' + axis.upper()) if axis else ''}: ×{f:.3f}"
            self.session.history.execute(m["kind"].title(), patches)
        except (SceneError, ValueError) as e:
            self._status(str(e))
            return
        extra = f"  · locked (not moved): {', '.join(m['locked'])}" if m["locked"] else ""
        self._status(f"{text}{'  · snapping' if snap else ''}   X/Y/Z axis · Ctrl snap · LMB/Enter confirm · "
                     f"RMB/Esc cancel{extra}")

    # ------------------------------------------------------------ keys
    def keyPressEvent(self, ev):
        k, mods = ev.key(), ev.modifiers()
        keypad = bool(mods & Qt.KeypadModifier)
        if self._modal is not None:
            if k in (Qt.Key_Escape,):
                self._end_modal(False)
            elif k in (Qt.Key_Return, Qt.Key_Enter):
                self._end_modal(True)
            elif k in (Qt.Key_X, Qt.Key_Y, Qt.Key_Z):
                ax = {Qt.Key_X: "x", Qt.Key_Y: "y", Qt.Key_Z: "z"}[k]
                self._modal["axis"] = None if self._modal["axis"] == ax else ax
                self._update_modal(QPointF(self.mapFromGlobal(self.cursor().pos())), mods)
            return
        if k == Qt.Key_G and not mods & Qt.ControlModifier:
            self.start_modal("move")
        elif k == Qt.Key_R and not mods & Qt.ControlModifier:
            self.start_modal("rotate")
        elif k == Qt.Key_S and not mods & (Qt.ControlModifier | Qt.ShiftModifier):
            self.start_modal("scale")
        elif k == Qt.Key_F:
            self.frame_selected()
        elif k == Qt.Key_Home:
            self.frame_selected(all_objects=True)
        elif keypad and k in (Qt.Key_1, Qt.Key_3, Qt.Key_7):
            self.camera_view = False
            name = {Qt.Key_1: "front", Qt.Key_3: "right", Qt.Key_7: "top"}[k]
            if mods & Qt.ControlModifier:
                name = {"front": "back", "right": "left", "top": "bottom"}[name]
            self.cam.set_named(name)
            self.update()
        elif keypad and k == Qt.Key_5:
            self.cam.ortho = not self.cam.ortho
            self.update()
        elif keypad and k == Qt.Key_0:
            self.toggle_camera_view()
        else:
            super().keyPressEvent(ev)

    def toggle_camera_view(self):
        if self.session.doc.active_camera_id is None:
            self._status("No active scene camera")
            return
        self.camera_view = not self.camera_view
        self.update()

    def view_description(self) -> str:
        doc = self.session.doc
        if self.camera_view and doc.active_camera_id in doc.objects:
            cam = doc.objects[doc.active_camera_id]
            c = cam.camera
            lens = f"{c['focal_length_mm']:.0f} mm" if c["projection"] == "perspective" else f"ortho {c['ortho_scale']:.2f} m"
            return f"Camera view · {cam.name} · {lens}"
        return f"{'Orthographic' if self.cam.ortho else 'Perspective'} navigation view (not a scene camera)"


def _axis_angle(axis, angle):
    x, y, z = axis
    c, s, C = math.cos(angle), math.sin(angle), 1 - math.cos(angle)
    return np.array([[c + x * x * C, x * y * C - z * s, x * z * C + y * s],
                     [y * x * C + z * s, c + y * y * C, y * z * C - x * s],
                     [z * x * C - y * s, z * y * C + x * s, c + z * z * C]])
