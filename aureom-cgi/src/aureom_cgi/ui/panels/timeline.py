"""Timeline: transport controls, scrubbing ruler, keyframe rows.

Keys are shown for the selected objects (and their lights, cameras and
materials); with nothing selected every track is shown. Keyframes are amber
diamonds; the line leaving a key shows its interpolation (step = hold, solid =
linear, dashed = eased)."""
from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QLabel, QMenu, QSizePolicy, QToolButton, QVBoxLayout, QWidget)

from ...core.animation import INTERPOLATIONS
from ..icons import icon
from ..theme import C, qc
from ..widgets import IntField

LABEL_W = 170
RULER_H = 22
ROW_H = 18
PROP_NAMES = {"transform.location": "Location", "transform.rotation": "Rotation", "transform.scale": "Scale",
              "light.power": "Power", "light.color": "Colour", "light.spot_size_deg": "Cone angle",
              "camera.focal_length_mm": "Focal length", "camera.dof.focus_distance": "Focus distance",
              "material.base_color": "Base colour", "material.emission_color": "Emission colour",
              "material.emission_strength": "Emission strength", "material.roughness": "Roughness",
              "material.metallic": "Metallic", "world.strength": "World strength"}


class KeyView(QWidget):
    frame_scrubbed = Signal(int)

    def __init__(self, host):
        super().__init__()
        self.host = host
        self.s = host.session
        self.setMinimumHeight(RULER_H + ROW_H * 3)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Expanding)
        self.setFocusPolicy(Qt.StrongFocus)
        self.view0, self.view1 = 0.0, 100.0
        self.selected: set[tuple[str, int]] = set()
        self._drag = None
        self._fitted_for = None

    # ------------------------------------------------------------ geometry
    def fit(self):
        tl = self.s.doc.timeline
        pad = max(2, (tl["frame_end"] - tl["frame_start"]) * 0.04)
        self.view0, self.view1 = tl["frame_start"] - pad, tl["frame_end"] + pad
        self.update()

    def x_of(self, f: float) -> float:
        w = max(1, self.width() - LABEL_W - 8)
        return LABEL_W + (f - self.view0) / max(1e-6, self.view1 - self.view0) * w

    def f_of(self, x: float) -> float:
        w = max(1, self.width() - LABEL_W - 8)
        return self.view0 + (x - LABEL_W) / w * (self.view1 - self.view0)

    def rows(self):
        doc = self.s.doc
        sel = [i for i in self.s.selection.ids if i in doc.objects]
        targets = []
        for oid in sel:
            o = doc.objects[oid]
            targets.append((oid, o.name))
            if o.mesh:
                for mid in o.mesh.material_slots:
                    if mid and mid in doc.materials and (mid, doc.materials[mid].name) not in targets:
                        targets.append((mid, doc.materials[mid].name))
        rows = []
        if sel:
            for tid, name in targets:
                for t in doc.tracks_for(tid):
                    rows.append((f"{name} · {PROP_NAMES.get(t.property, t.property)}", t))
        else:
            for t in sorted(doc.tracks.values(), key=lambda t: (t.target_id, t.property)):
                tname = doc.objects[t.target_id].name if t.target_id in doc.objects else \
                    doc.materials[t.target_id].name if t.target_id in doc.materials else "World"
                rows.append((f"{tname} · {PROP_NAMES.get(t.property, t.property)}", t))
        return rows

    def key_at(self, pos):
        y0 = RULER_H
        for i, (_, t) in enumerate(self.rows()):
            cy = y0 + i * ROW_H + ROW_H / 2
            if abs(pos.y() - cy) <= ROW_H / 2:
                for k in t.keys:
                    if abs(self.x_of(k["frame"]) - pos.x()) <= 6:
                        return (t.id, k["frame"])
        return None

    # ------------------------------------------------------------ painting
    def paintEvent(self, ev):
        tl = self.s.doc.timeline
        key = (self.s.doc.project_id, tl["frame_start"], tl["frame_end"])
        if self._fitted_for != key:
            self._fitted_for = key
            self.fit()
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        w, h = self.width(), self.height()
        p.fillRect(self.rect(), qc("bg2"))
        p.fillRect(QRectF(0, 0, LABEL_W, h), qc("bg1"))
        x0, x1 = self.x_of(tl["frame_start"]), self.x_of(tl["frame_end"])
        p.fillRect(QRectF(x0, 0, x1 - x0, h), QColor(255, 255, 255, 9))
        p.fillRect(QRectF(LABEL_W, 0, w - LABEL_W, RULER_H), qc("bg1"))
        span = self.view1 - self.view0
        step = max(1, 10 ** math.floor(math.log10(max(1.0, span / 8))))
        for mult in (1, 2, 5):
            if span / (step * mult) <= 12:
                step *= mult
                break
        f = math.floor(self.view0 / step) * step
        small = QFont(self.font())
        small.setPointSizeF(8.0)
        p.setFont(small)
        while f <= self.view1:
            x = self.x_of(f)
            if x >= LABEL_W:
                p.setPen(QPen(qc("line"), 1))
                p.drawLine(QPointF(x, RULER_H - 6), QPointF(x, h))
                p.setPen(qc("text_muted"))
                p.drawText(QPointF(x + 3, RULER_H - 8), str(int(f)))
            f += step
        for fr, label in ((tl["frame_start"], "start"), (tl["frame_end"], "end")):
            x = self.x_of(fr)
            p.setPen(QPen(qc("copper_dim"), 1.5))
            p.drawLine(QPointF(x, 0), QPointF(x, h))
        rows = self.rows()
        p.setFont(self.font())
        for i, (label, t) in enumerate(rows):
            y = RULER_H + i * ROW_H
            if i % 2:
                p.fillRect(QRectF(0, y, w, ROW_H), QColor(0, 0, 0, 22))
            p.setPen(qc("text_dim"))
            p.drawText(QRectF(8, y, LABEL_W - 12, ROW_H), Qt.AlignVCenter | Qt.AlignLeft,
                       p.fontMetrics().elidedText(label, Qt.ElideRight, LABEL_W - 14))
            cy = y + ROW_H / 2
            keys = t.keys
            for k0, k1 in zip(keys, keys[1:]):
                xa, xb = self.x_of(k0["frame"]), self.x_of(k1["frame"])
                it = k0["interpolation"]
                pen = QPen(qc("amber_dim"), 1.4, Qt.SolidLine if it in ("linear", "constant") else Qt.DashLine)
                p.setPen(pen)
                if it == "constant":
                    p.drawLine(QPointF(xa, cy), QPointF(xb, cy))
                    p.drawLine(QPointF(xb, cy - 4), QPointF(xb, cy + 4))
                else:
                    p.drawLine(QPointF(xa, cy), QPointF(xb, cy))
            for k in keys:
                x = self.x_of(k["frame"])
                if self._drag and (t.id, k["frame"]) in self.selected and self._drag.get("moved"):
                    x = self.x_of(k["frame"] + self._drag["delta"])
                sel = (t.id, k["frame"]) in self.selected
                r = 5.5 if sel else 4.5
                poly = QPolygonF([QPointF(x, cy - r), QPointF(x + r, cy), QPointF(x, cy + r), QPointF(x - r, cy)])
                p.setBrush(qc("amber"))
                p.setPen(QPen(QColor(C["text"]) if sel else qc("amber_dim"), 1.4 if sel else 1))
                p.drawPolygon(poly)
        if not rows:
            p.setPen(qc("text_muted"))
            p.drawText(QRectF(LABEL_W + 10, RULER_H, w - LABEL_W, ROW_H * 2), Qt.AlignVCenter,
                       "No keyframes for the selection. Select an object and press I (or ◆) to key its transform.")
        cf = self.s.current_frame
        x = self.x_of(cf)
        p.setPen(QPen(qc("cobalt_hi"), 2))
        p.drawLine(QPointF(x, 0), QPointF(x, h))
        lab = str(cf)
        fw = p.fontMetrics().horizontalAdvance(lab) + 10
        p.setBrush(qc("cobalt"))
        p.setPen(Qt.NoPen)
        p.drawRoundedRect(QRectF(x - fw / 2, 2, fw, RULER_H - 6), 3, 3)
        p.setPen(QColor("white"))
        p.drawText(QRectF(x - fw / 2, 2, fw, RULER_H - 6), Qt.AlignCenter, lab)
        p.end()

    # ------------------------------------------------------------ mouse
    def mousePressEvent(self, ev):
        self.setFocus()
        pos = ev.position()
        if ev.button() == Qt.MiddleButton:
            self._drag = {"pan": pos.x(), "v0": self.view0, "v1": self.view1}
            return
        if ev.button() == Qt.RightButton:
            k = self.key_at(pos)
            if k and k not in self.selected:
                self.selected = {k}
                self.update()
            self._menu(ev.globalPosition().toPoint())
            return
        if pos.x() < LABEL_W:
            return
        k = self.key_at(pos)
        if k is not None and pos.y() > RULER_H:
            if ev.modifiers() & Qt.ShiftModifier:
                self.selected ^= {k}
            elif k not in self.selected:
                self.selected = {k}
            self._drag = {"keys": True, "start": round(self.f_of(pos.x())), "delta": 0, "moved": False}
            self.update()
            return
        if not ev.modifiers() & Qt.ShiftModifier:
            self.selected = set()
        self._drag = {"scrub": True}
        self.frame_scrubbed.emit(round(self.f_of(pos.x())))

    def mouseMoveEvent(self, ev):
        if not self._drag:
            return
        pos = ev.position()
        if "pan" in self._drag:
            df = (self._drag["pan"] - pos.x()) / max(1, self.width() - LABEL_W) * (self._drag["v1"] - self._drag["v0"])
            self.view0, self.view1 = self._drag["v0"] + df, self._drag["v1"] + df
            self.update()
        elif "scrub" in self._drag:
            self.frame_scrubbed.emit(round(self.f_of(pos.x())))
        elif "keys" in self._drag:
            d = round(self.f_of(pos.x())) - self._drag["start"]
            self._drag["delta"], self._drag["moved"] = d, self._drag["moved"] or d != 0
            self.update()

    def mouseReleaseEvent(self, ev):
        d = self._drag
        self._drag = None
        if d and d.get("keys") and d.get("moved") and d["delta"]:
            sel = list(self.selected)
            if self.host.act(self.s.editor.move_keyframes, sel, d["delta"]) is not False:
                self.selected = {(t, f + d["delta"]) for t, f in sel}
        self.update()

    def wheelEvent(self, ev):
        steps = ev.angleDelta().y() / 120.0
        if ev.modifiers() & Qt.ShiftModifier:
            df = (self.view1 - self.view0) * 0.1 * -steps
            self.view0 += df
            self.view1 += df
        else:
            c = self.f_of(ev.position().x()) if ev.position().x() > LABEL_W else (self.view0 + self.view1) / 2
            s = 0.85 ** steps
            self.view0 = c - (c - self.view0) * s
            self.view1 = c + (self.view1 - c) * s
        self.update()

    def keyPressEvent(self, ev):
        if ev.key() in (Qt.Key_Delete, Qt.Key_Backspace, Qt.Key_X) and self.selected:
            self.delete_selected()
        elif ev.key() == Qt.Key_C and ev.modifiers() & Qt.ControlModifier:
            self.copy()
        elif ev.key() == Qt.Key_V and ev.modifiers() & Qt.ControlModifier:
            self.paste()
        elif ev.key() == Qt.Key_Home:
            self.fit()
        else:
            super().keyPressEvent(ev)

    # ------------------------------------------------------------ actions
    def delete_selected(self):
        if self.selected:
            self.host.act(self.s.editor.delete_keyframes, list(self.selected))
            self.selected = set()

    def copy(self):
        n = self.s.editor.copy_keyframes(list(self.selected))
        self.host.statusBar().showMessage(f"Copied {n} keyframe(s)", 3000)

    def paste(self):
        target = None
        cb = self.s.editor.key_clipboard
        if cb and len({i["target_id"] for i in cb}) == 1 and self.s.selection.active and \
                self.s.selection.active != cb[0]["target_id"] and cb[0]["property"].startswith("transform."):
            target = self.s.selection.active
        n = self.host.act(self.s.editor.paste_keyframes, self.s.current_frame, target)
        if n:
            self.host.statusBar().showMessage(f"Pasted {n} keyframe(s) at frame {self.s.current_frame}", 3000)

    def set_interp(self, interp):
        if self.selected:
            self.host.act(self.s.editor.set_key_interpolation, list(self.selected), interp)

    def _menu(self, gpos):
        m = QMenu(self)
        sub = m.addMenu("Interpolation")
        for it in INTERPOLATIONS:
            sub.addAction({"constant": "Hold (constant)", "linear": "Linear", "ease_in": "Ease in", "ease_out": "Ease out",
                           "ease_in_out": "Ease in-out"}[it], lambda it=it: self.set_interp(it)).setEnabled(bool(self.selected))
        m.addAction("Copy\tCtrl+C", self.copy).setEnabled(bool(self.selected))
        m.addAction(f"Paste at frame {self.s.current_frame}\tCtrl+V", self.paste).setEnabled(bool(self.s.editor.key_clipboard))
        m.addAction("Delete\tDel", self.delete_selected).setEnabled(bool(self.selected))
        m.addSeparator()
        m.addAction("Frame playback range\tHome", self.fit)
        m.exec(gpos)


class TimelinePanel(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.s = host.session
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 4)
        lay.setSpacing(3)
        bar = QHBoxLayout()
        bar.setSpacing(3)

        def tb(ic, tip, cb, checkable=False):
            b = QToolButton()
            b.setIcon(icon(ic))
            b.setToolTip(tip)
            b.setCheckable(checkable)
            b.clicked.connect(cb)
            b.setAutoRaise(True)
            bar.addWidget(b)
            return b
        tb("jump_start", "Jump to start (Shift+Left)", lambda: host.set_frame(self.s.doc.timeline["frame_start"]))
        tb("key_prev", "Previous keyframe (Down)", lambda: host.jump_key(-1))
        tb("step_back", "Step back one frame (Left)", lambda: host.step_frame(-1))
        self.play_btn = tb("play", "Play / pause (Space)", host.toggle_play)
        tb("step_fwd", "Step forward one frame (Right)", lambda: host.step_frame(1))
        tb("key_next", "Next keyframe (Up)", lambda: host.jump_key(1))
        tb("jump_end", "Jump to end (Shift+Right)", lambda: host.set_frame(self.s.doc.timeline["frame_end"]))
        self.loop_btn = tb("loop", "Loop playback", self._loop, checkable=True)
        bar.addSpacing(10)
        bar.addWidget(QLabel("Frame"))
        self.frame = IntField(0, 1_000_000)
        self.frame.setFixedWidth(70)
        self.frame.edited.connect(host.set_frame)
        bar.addWidget(self.frame)
        bar.addWidget(QLabel("Start"))
        self.start = IntField(0, 1_000_000)
        self.start.setFixedWidth(60)
        self.start.edited.connect(lambda v: host.act(self.s.editor.set_timeline, frame_start=v))
        bar.addWidget(self.start)
        bar.addWidget(QLabel("End"))
        self.end = IntField(0, 1_000_000)
        self.end.setFixedWidth(60)
        self.end.edited.connect(lambda v: host.act(self.s.editor.set_timeline, frame_end=v))
        bar.addWidget(self.end)
        self.rate = QLabel()
        self.rate.setObjectName("hint")
        bar.addWidget(self.rate)
        bar.addStretch(1)
        self.perf = QLabel()
        self.perf.setObjectName("hint")
        bar.addWidget(self.perf)
        bar.addSpacing(10)
        bar.addWidget(QLabel("New keys"))
        self.interp = QComboBox()
        for it, label in (("linear", "Linear"), ("constant", "Hold"), ("ease_in_out", "Ease in-out"), ("ease_in", "Ease in"),
                          ("ease_out", "Ease out")):
            self.interp.addItem(label, it)
        bar.addWidget(self.interp)
        kb = QToolButton()
        kb.setIcon(icon("keyframe_add", C["amber"]))
        kb.setText(" Key transform")
        kb.setToolButtonStyle(Qt.ToolButtonTextBesideIcon)
        kb.setToolTip("Insert location/rotation/scale keys for the selection at the current frame (I)")
        kb.clicked.connect(host.insert_keys)
        bar.addWidget(kb)
        lay.addLayout(bar)
        self.keys = KeyView(host)
        self.keys.frame_scrubbed.connect(host.set_frame)
        lay.addWidget(self.keys, 1)
        self.refresh()

    def new_key_interpolation(self) -> str:
        return self.interp.currentData()

    def _loop(self):
        self.host.act(self.s.editor.set_timeline, loop=self.loop_btn.isChecked())

    def refresh(self):
        tl = self.s.doc.timeline
        self.frame.set_quiet(self.s.current_frame)
        self.start.set_quiet(tl["frame_start"])
        self.end.set_quiet(tl["frame_end"])
        self.loop_btn.setChecked(tl["loop"])
        num, den = tl["fps_num"], tl["fps_den"]
        self.rate.setText(f"  {num / den:.3f} fps ({num}/{den})")
        self.play_btn.setIcon(icon("pause" if self.host.playing else "play"))
        self.keys.update()

    def set_perf(self, text: str):
        self.perf.setText(text)
