"""Left panel: object creation, object-level modelling tools, transform tools."""
from __future__ import annotations

from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QGridLayout, QHBoxLayout, QLabel, QPushButton, QToolButton,
                               QVBoxLayout, QWidget)

from ..icons import icon
from ..theme import C
from ..widgets import NumField, VecRow, form, hline, section


def tile(ic, text, tip, cb, color=None):
    b = QToolButton()
    b.setObjectName("tile")
    b.setIcon(icon(ic, color))
    b.setIconSize(QSize(26, 26))
    b.setText(text)
    b.setToolTip(tip)
    b.setToolButtonStyle(Qt.ToolButtonTextUnderIcon)
    b.setMinimumSize(62, 56)
    b.clicked.connect(cb)
    return b


class CreatePanel(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.s = host.session
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 6, 4, 6)
        lay.setSpacing(6)
        lay.addWidget(section("Primitives"))
        g = QGridLayout()
        g.setSpacing(4)
        prims = [("cube", "Cube"), ("plane", "Plane"), ("sphere", "Sphere"), ("cylinder", "Cylinder"), ("cone", "Cone"),
                 ("torus", "Torus")]
        for i, (p, label) in enumerate(prims):
            g.addWidget(tile(p, label, f"Add a {label.lower()} at the origin (1 m)", lambda _=False, p=p: host.add_primitive(p)),
                        i // 3, i % 3)
        lay.addLayout(g)
        lay.addWidget(section("Lights & cameras"))
        g = QGridLayout()
        g.setSpacing(4)
        items = [("light_point", "Point", lambda: host.add_light("point")), ("light_spot", "Spot", lambda: host.add_light("spot")),
                 ("light_area", "Area", lambda: host.add_light("area")), ("light_sun", "Sun", lambda: host.add_light("sun")),
                 ("camera", "Camera", host.add_camera), ("empty", "Empty", host.add_empty)]
        for i, (ic, label, cb) in enumerate(items):
            g.addWidget(tile(ic, label, f"Add {label.lower()}", cb, C["amber"] if ic.startswith("light") else None), i // 3, i % 3)
        lay.addLayout(g)
        tp = QPushButton(icon("light_area", C["amber"]), "Three-point lighting")
        tp.setToolTip("Key, fill and rim lights aimed at the selection (or the scene centre)")
        tp.clicked.connect(host.three_point)
        lay.addWidget(tp)
        lay.addWidget(hline())
        lay.addWidget(section("Modelling (object level)"))
        self.model_buttons = []
        g = QGridLayout()
        g.setSpacing(4)
        mods = [("bevel", "Bevel"), ("subdivision", "Subdivide"), ("solidify", "Solidify"), ("boolean", "Boolean")]
        for i, (m, label) in enumerate(mods):
            b = QPushButton(icon(m), label)
            b.setToolTip(f"Add a {m} modifier to the active mesh" + (" (operand: the other selected mesh)" if m == "boolean" else ""))
            b.clicked.connect(lambda _=False, m=m: host.add_modifier(m))
            g.addWidget(b, i // 2, i % 2)
            self.model_buttons.append(b)
        lay.addLayout(g)
        row = QHBoxLayout()
        for mode, label in (("flat", "Flat"), ("smooth", "Smooth"), ("auto", "Auto")):
            b = QPushButton(label)
            b.setToolTip(f"{label} shading for selected meshes")
            b.clicked.connect(lambda _=False, m=mode: host.act(self.s.editor.set_shading,
                                                                  [i for i in self.s.selection.ids if self.s.doc.objects[i].type == "mesh"], m))
            row.addWidget(b)
            self.model_buttons.append(b)
        lay.addLayout(row)
        row = QHBoxLayout()
        self.dup = QPushButton(icon("duplicate"), "Duplicate")
        self.dup.clicked.connect(host.duplicate)
        self.dele = QPushButton(icon("delete"), "Delete")
        self.dele.clicked.connect(host.delete_selected)
        row.addWidget(self.dup)
        row.addWidget(self.dele)
        lay.addLayout(row)
        proc = QPushButton(icon("procedural"), "Procedural tools…")
        proc.setToolTip("Arrays, circular arrays, façades, turntables, terrain from a height map")
        proc.clicked.connect(host.procedural_dialog)
        lay.addWidget(proc)
        note = QLabel("Vertex/edge/face editing is a later milestone; modelling here is object-level.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        lay.addWidget(note)
        lay.addWidget(hline())
        lay.addWidget(section("Transform tools"))
        f = form()
        self.pivot = QComboBox()
        for k, label in (("median", "Median point"), ("individual", "Individual origins"), ("active", "Active object"),
                         ("world_origin", "World origin")):
            self.pivot.addItem(label, k)
        f.addRow("Pivot", self.pivot)
        self.snap = QCheckBox("Snap to grid / angle")
        self.snap.setToolTip("Snap moves to the grid step and rotations to the angle step. Hold Ctrl while dragging "
                             "in the viewport to invert this setting.")
        self.snap_step = NumField(0.001, 100, 3, 0.05, "m")
        self.snap_step.setValue(0.1)
        self.rot_snap = NumField(0.1, 180, 1, 5, "°")
        self.rot_snap.setValue(15)
        f.addRow("", self.snap)
        f.addRow("Grid step", self.snap_step)
        f.addRow("Angle step", self.rot_snap)
        lay.addLayout(f)
        f = form()
        self.space = QComboBox()
        self.space.addItem("World axes", "world")
        self.space.addItem("Local axes", "local")
        self.move = VecRow(-1e4, 1e4, 3, 0.1, "m")
        self.rot = VecRow(-3600, 3600, 1, 15, "°")
        self.scl = NumField(0.001, 1000, 3, 0.1)
        self.scl.setValue(1.0)
        f.addRow("Axes", self.space)
        f.addRow("Move by", self.move)
        f.addRow("Rotate by", self.rot)
        f.addRow("Scale by", self.scl)
        lay.addLayout(f)
        row = QHBoxLayout()
        bm = QPushButton("Move")
        bm.clicked.connect(lambda: host.act(self.s.editor.translate, self.s.selection.ids, self.move.values(),
                                            self.space.currentData(), self.snap_step.value() if self.snap.isChecked() else None))
        br = QPushButton("Rotate")
        br.clicked.connect(lambda: host.act(self.s.editor.rotate, self.s.selection.ids, self.rot.values(),
                                            self.pivot.currentData(), self.s.selection.active))
        bs = QPushButton("Scale")
        bs.clicked.connect(lambda: host.act(self.s.editor.scale, self.s.selection.ids, self.scl.value(),
                                            self.pivot.currentData(), self.s.selection.active))
        for b in (bm, br, bs):
            row.addWidget(b)
            self.model_buttons.append(b)
        lay.addLayout(row)
        hint = QLabel("Viewport: drag the axis arrows, or press G / R / S then X, Y or Z to constrain. "
                      "Each drag is one undo step.")
        hint.setObjectName("hint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)
        self.refresh()

    def refresh(self):
        has = bool(self.s.selection.ids)
        mesh = self.s.selection.active in self.s.doc.objects and self.s.doc.objects[self.s.selection.active].type == "mesh"
        for b in self.model_buttons[:4]:
            b.setEnabled(mesh)
        for b in self.model_buttons[4:]:
            b.setEnabled(has)
        self.dup.setEnabled(has)
        self.dele.setEnabled(has)
