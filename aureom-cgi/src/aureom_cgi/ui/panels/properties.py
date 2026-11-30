"""Properties panel: Object · Modifiers · Material · Light · Camera · World · Render."""
from __future__ import annotations

import math
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QGridLayout, QHBoxLayout, QInputDialog, QLabel, QLineEdit,
                               QListWidget, QListWidgetItem, QMenu, QPushButton, QScrollArea, QTabWidget, QToolButton,
                               QVBoxLayout, QWidget)

from ...core import math3d
from ...core.animation import COMMON_RATES
from ...core.params import Param
from ...core.presets import MATERIAL_PRESETS
from ...core.primitives import PRIMITIVE_PARAMS
from ...core.scene import LIGHT_KINDS, MODIFIER_SPECS, RENDER_SPEC, TEXTURE_SLOTS
from ..icons import icon
from ..theme import C
from ..widgets import ColorButton, IntField, NumField, VecRow, form, hline, section
from .paramform import ParamForm


def scroll(widget: QWidget) -> QScrollArea:
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setWidget(widget)
    sa.setFrameShape(QScrollArea.NoFrame)
    sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)     # pages reflow to the dock width
    return sa


def grid(buttons, cols=2) -> QGridLayout:
    g = QGridLayout()
    g.setSpacing(4)
    for i, b in enumerate(buttons):
        g.addWidget(b, i // cols, i % cols)
    return g


def key_button(tip: str, cb) -> QToolButton:
    b = QToolButton()
    b.setIcon(icon("key", C["amber"]))
    b.setToolTip(tip)
    b.setAutoRaise(True)
    b.clicked.connect(cb)
    return b


class Page(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.s = host.session
        self.lay = QVBoxLayout(self)
        self.lay.setContentsMargins(6, 6, 6, 6)
        self.lay.setSpacing(6)
        self.placeholder = QLabel()
        self.placeholder.setObjectName("hint")
        self.placeholder.setWordWrap(True)
        self.lay.addWidget(self.placeholder)
        self.body = QWidget()
        self.body_lay = QVBoxLayout(self.body)
        self.body_lay.setContentsMargins(0, 0, 0, 0)
        self.body_lay.setSpacing(6)
        self.lay.addWidget(self.body)
        self.lay.addStretch(1)

    @property
    def ed(self):
        return self.s.editor

    @property
    def doc(self):
        return self.s.doc

    def show_body(self, on: bool, hint: str = ""):
        self.body.setVisible(on)
        self.placeholder.setVisible(not on)
        self.placeholder.setText(hint)

    def active(self):
        a = self.s.selection.active
        return self.doc.objects.get(a) if a else None

    def animated(self, target, prop):
        return self.doc.find_track(target, prop) is not None

    def edit_or_key(self, target, prop, value, setter, merge_key=None):
        """Animated properties are keyed at the current frame; others are set."""
        if self.animated(target, prop):
            tr = self.doc.find_track(target, prop)
            interp = next((k["interpolation"] for k in tr.keys if k["frame"] == self.s.current_frame), "linear")
            self.host.act(self.ed.insert_keyframe, target, prop, self.s.current_frame, value, interp)
        else:
            self.host.act(setter, merge_key=merge_key) if merge_key else self.host.act(setter)

    def refresh(self):
        pass


# ===================================================================== Object
class ObjectPage(Page):
    def __init__(self, host):
        super().__init__(host)
        b = self.body_lay
        row = QHBoxLayout()
        self.name = QLineEdit()
        self.name.editingFinished.connect(self._rename)
        self.type_label = QLabel()
        self.type_label.setObjectName("hint")
        row.addWidget(self.name, 1)
        row.addWidget(self.type_label)
        b.addLayout(row)
        self.id_label = QLabel()
        self.id_label.setObjectName("hint")
        self.id_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
        b.addWidget(self.id_label)
        b.addWidget(section("Transform"))
        sp = QHBoxLayout()
        sp.addWidget(QLabel("Location space"))
        self.space = QComboBox()
        self.space.addItem("Local (relative to parent)", "local")
        self.space.addItem("World", "world")
        self.space.currentIndexChanged.connect(lambda _: self.refresh())
        sp.addWidget(self.space, 1)
        b.addLayout(sp)
        f = form()
        self.loc = VecRow(-1e5, 1e5, 4, 0.05, "m")
        self.rot = VecRow(-1e5, 1e5, 2, 5.0, "°")
        self.scl = VecRow(-1e4, 1e4, 4, 0.05)
        self.loc.edited.connect(lambda i, v: self._edit_vec("location", i, v))
        self.rot.edited.connect(lambda i, v: self._edit_vec("rotation", i, v))
        self.scl.edited.connect(lambda i, v: self._edit_vec("scale", i, v))
        for label, w, prop in (("Location", self.loc, "location"), ("Rotation XYZ", self.rot, "rotation"), ("Scale", self.scl, "scale")):
            r = QHBoxLayout()
            r.addWidget(w, 1)
            r.addWidget(key_button(f"Insert {prop} keyframe at the current frame (I)",
                                   lambda _=False, p=prop: self._key(p)))
            f.addRow(label, r)
        b.addLayout(f)
        rr = QHBoxLayout()
        for text, args in (("Reset location", (True, False, False)), ("Reset rotation", (False, True, False)),
                           ("Reset scale", (False, False, True))):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, a=args: self._reset(*a))
            rr.addWidget(btn)
        b.addLayout(rr)
        self.anim_note = QLabel()
        self.anim_note.setObjectName("hint")
        self.anim_note.setWordWrap(True)
        b.addWidget(self.anim_note)
        b.addWidget(section("Relations"))
        f2 = form()
        self.parent = QComboBox()
        self.parent.currentIndexChanged.connect(self._parent_changed)
        self.keep = QCheckBox("Keep world transform")
        self.keep.setChecked(True)
        f2.addRow("Parent", self.parent)
        f2.addRow("", self.keep)
        b.addLayout(f2)
        self.colls = QVBoxLayout()
        b.addWidget(QLabel("Collections"))
        b.addLayout(self.colls)
        b.addWidget(section("Visibility"))
        self.vis = QCheckBox("Visible in viewport")
        self.rvis = QCheckBox("Visible in render")
        self.lock = QCheckBox("Locked (prevents edits)")
        for w, flag in ((self.vis, "visible"), (self.rvis, "render_visible"), (self.lock, "locked")):
            w.toggled.connect(lambda v, fl=flag: self._flag(fl, v))
            b.addWidget(w)
        self.refresh()

    def refresh(self):
        o = self.active()
        if o is None:
            self.show_body(False, "Select an object in the viewport or the scene hierarchy.")
            return
        self.show_body(True)
        self.name.setText(o.name)
        self.type_label.setText(o.type.upper() + (f" · {o.mesh.source.get('primitive', 'mesh data')}" if o.mesh else ""))
        self.id_label.setText(f"Stable id {o.id}")
        frame = self.s.current_frame
        over = self.doc.animated_values(frame) if self.doc.tracks else {}
        if self.space.currentData() == "world" and o.parent_id:
            loc = self.ed.world_location(o.id)
        else:
            loc = over.get((o.id, "transform.location"), o.transform.location)
        self.loc.set_values(loc)
        self.rot.set_values(over.get((o.id, "transform.rotation"), o.transform.rotation))
        self.scl.set_values(over.get((o.id, "transform.scale"), o.transform.scale))
        animated = [p for p in ("location", "rotation", "scale") if self.animated(o.id, f"transform.{p}")]
        for w, p in ((self.loc, "location"), (self.rot, "rotation"), (self.scl, "scale")):
            for fld in w.fields:
                fld.setStyleSheet(f"background: {C['amber_dim']}40;" if p in animated else "")
                fld.setEnabled(not o.locked)
        self.anim_note.setText(f"Animated: {', '.join(animated)} — values shown at frame {frame}; editing keys that "
                               "property at the current frame." if animated else "")
        self.anim_note.setVisible(bool(animated))
        self.parent.blockSignals(True)
        self.parent.clear()
        self.parent.addItem("— none —", None)
        banned = {o.id} | set(self.doc.descendants(o.id))
        for other in sorted(self.doc.objects.values(), key=lambda x: x.name.lower()):
            if other.id not in banned:
                self.parent.addItem(other.name, other.id)
        self.parent.setCurrentIndex(max(0, self.parent.findData(o.parent_id)))
        self.parent.blockSignals(False)
        while self.colls.count():
            item = self.colls.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not self.doc.collections:
            lab = QLabel("No collections (object is in the scene root)")
            lab.setObjectName("hint")
            self.colls.addWidget(lab)
        for cid, c in self.doc.collections.items():
            cb = QCheckBox(c.name)
            cb.setChecked(cid in o.collection_ids)
            cb.toggled.connect(lambda v, cid=cid, oid=o.id: self.host.act(
                self.ed.set_collection_membership, [oid], cid, "link" if v else "unlink"))
            self.colls.addWidget(cb)
        for w, v in ((self.vis, o.visible), (self.rvis, o.render_visible), (self.lock, o.locked)):
            w.blockSignals(True)
            w.setChecked(v)
            w.blockSignals(False)

    def _rename(self):
        o = self.active()
        if o and self.name.text().strip() and self.name.text() != o.name:
            self.host.act(self.ed.rename, "objects", o.id, self.name.text())

    def _edit_vec(self, prop, i, v):
        o = self.active()
        if o is None:
            return
        if prop == "location" and self.space.currentData() == "world" and o.parent_id:
            cur = list(self.ed.world_location(o.id))
            cur[i] = v
            self.host.act(self.ed.set_world_location, o.id, cur, merge_key=f"{o.id}:loc{i}")
            return
        frame_vals = self.doc.animated_values(self.s.current_frame) if self.doc.tracks else {}
        cur = list(frame_vals.get((o.id, f"transform.{prop}"), getattr(o.transform, prop)))
        cur[i] = v
        self.edit_or_key(o.id, f"transform.{prop}", cur,
                         lambda merge_key=None: self.ed.set_transform(o.id, **{prop: cur}, merge_key=merge_key),
                         merge_key=f"{o.id}:{prop}{i}")

    def _key(self, prop):
        o = self.active()
        if o:
            frame_vals = self.doc.animated_values(self.s.current_frame) if self.doc.tracks else {}
            val = frame_vals.get((o.id, f"transform.{prop}"), getattr(o.transform, prop))
            self.host.act(self.ed.insert_keyframe, o.id, f"transform.{prop}", self.s.current_frame, list(val))

    def _reset(self, loc, rot, scl):
        ids = self.s.selection.ids
        if ids:
            self.host.act(self.ed.reset_transform, ids, loc, rot, scl)

    def _parent_changed(self, _i):
        o = self.active()
        if o:
            pid = self.parent.currentData()
            if pid != o.parent_id:
                if self.host.act(self.ed.set_parent, [o.id], pid, self.keep.isChecked()) is False:
                    self.refresh()

    def _flag(self, flag, value):
        ids = self.s.selection.ids
        if ids:
            self.host.act(self.ed.set_flag, ids, flag, value)


# ===================================================================== Modifiers / geometry
MOD_ICONS = {"bevel": "bevel", "subdivision": "subdivision", "solidify": "solidify", "boolean": "boolean"}


class ModifiersPage(Page):
    def __init__(self, host):
        super().__init__(host)
        b = self.body_lay
        b.addWidget(section("Geometry"))
        self.prim_box = QWidget()
        self.prim_lay = QVBoxLayout(self.prim_box)
        self.prim_lay.setContentsMargins(0, 0, 0, 0)
        b.addWidget(self.prim_box)
        self.prim_form = None
        f = form()
        self.shading = QComboBox()
        for m, t in (("flat", "Flat"), ("smooth", "Smooth"), ("auto", "Auto smooth (by angle)")):
            self.shading.addItem(t, m)
        self.shading.currentIndexChanged.connect(self._shading)
        self.angle = NumField(0, 180, 1, 5, "°")
        self.angle.edited.connect(lambda v: self._shading())
        f.addRow("Shading", self.shading)
        f.addRow("Smooth angle", self.angle)
        b.addLayout(f)
        b.addWidget(hline())
        b.addWidget(section("Modifier stack (applied top to bottom)"))
        adds = []
        for t in MODIFIER_SPECS:
            btn = QPushButton(icon(MOD_ICONS[t]), t.title())
            btn.setToolTip(f"Add a {t} modifier to the active object")
            btn.clicked.connect(lambda _=False, t=t: self._add(t))
            adds.append(btn)
        b.addLayout(grid(adds))
        self.stack = QListWidget()
        self.stack.setMaximumHeight(110)
        self.stack.currentRowChanged.connect(lambda _: self._show_params())
        b.addWidget(self.stack)
        ctl = QHBoxLayout()
        self.up = QPushButton(icon("up"), "")
        self.up.setToolTip("Move modifier up")
        self.down = QPushButton(icon("down"), "")
        self.down.setToolTip("Move modifier down")
        self.enabled = QCheckBox("Enabled")
        self.inview = QCheckBox("In viewport")
        self.apply_btn = QPushButton(icon("apply"), "Apply")
        self.apply_btn.setToolTip("Bake the first modifier into the mesh (uses the engine; undoable)")
        self.remove_btn = QPushButton(icon("delete"), "Remove")
        self.up.clicked.connect(lambda: self._move(-1))
        self.down.clicked.connect(lambda: self._move(1))
        self.enabled.toggled.connect(lambda v: self._set(enabled=v))
        self.inview.toggled.connect(lambda v: self._set(show_in_viewport=v))
        self.apply_btn.clicked.connect(self._apply)
        self.remove_btn.clicked.connect(self._remove)
        for w in (self.up, self.down, self.enabled, self.inview):
            ctl.addWidget(w)
        ctl.addStretch(1)
        b.addLayout(ctl)
        ctl2 = QHBoxLayout()
        ctl2.addWidget(self.apply_btn)
        ctl2.addWidget(self.remove_btn)
        b.addLayout(ctl2)
        self.params_holder = QVBoxLayout()
        b.addLayout(self.params_holder)
        self.param_form = None
        self.diag = QLabel()
        self.diag.setWordWrap(True)
        b.addWidget(self.diag)
        self.refresh()

    def _obj(self):
        o = self.active()
        return o if o is not None and o.type == "mesh" else None

    def refresh(self):
        o = self._obj()
        if o is None:
            self.show_body(False, "Select a mesh object to edit its geometry and modifiers.")
            return
        self.show_body(True)
        src = o.mesh.source
        while self.prim_lay.count():
            item = self.prim_lay.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        self.prim_form = None
        if src["kind"] == "primitive":
            spec = {k: Param({float: "float", int: "int", bool: "bool"}[t], d, lo, hi)
                    for k, (t, d, lo, hi) in PRIMITIVE_PARAMS[src["primitive"]].items()}
            self.prim_form = ParamForm(spec, lambda n, v, oid=o.id: self.host.act(
                self.ed.set_primitive_params, oid, merge_key=f"{oid}:prim:{n}", **{n: v}))
            self.prim_form.set_values(src["params"])
            self.prim_lay.addWidget(QLabel(f"{src['primitive'].title()} parameters"))
            self.prim_lay.addWidget(self.prim_form)
        else:
            self.prim_form = QLabel(f"Mesh data {src['mesh_id']} (applied or imported geometry)")
            self.prim_form.setObjectName("hint")
            self.prim_lay.addWidget(self.prim_form)
        self.shading.blockSignals(True)
        self.shading.setCurrentIndex(self.shading.findData(o.mesh.shading))
        self.shading.blockSignals(False)
        self.angle.set_quiet(o.mesh.auto_smooth_angle_deg)
        self.angle.setEnabled(o.mesh.shading == "auto")
        row = self.stack.currentRow()
        self.stack.blockSignals(True)
        self.stack.clear()
        for m in o.mesh.modifiers:
            it = QListWidgetItem(icon(MOD_ICONS[m.type]), f"{m.name}" + ("" if m.enabled else "  (disabled)"))
            it.setData(Qt.UserRole, m.id)
            self.stack.addItem(it)
        self.stack.blockSignals(False)
        if o.mesh.modifiers:
            self.stack.setCurrentRow(min(max(row, 0), len(o.mesh.modifiers) - 1))
        self._show_params()
        msgs = []
        status = self.s.sync.mesh_for(o.id, self.s.current_frame)[1] if o.mesh.modifiers else "exact"
        if status == "evaluating":
            msgs.append(("hint", "Evaluating the modifier stack in the engine…"))
        if o.id in self.s.sync.errors:
            msgs.append(("badgeError", f"Engine: {self.s.sync.errors[o.id]}"))
        for d in self.s.sync.diagnostics.get(o.id, []):
            msgs.append(("badgeError" if d["severity"] == "error" else "badgeWarn", d["message"]))
        if self.s.engine is None:
            msgs.append(("hint", "Engine not running: modified geometry shows the base mesh until the engine starts."))
        self.diag.setText("<br>".join(f"<span style='color:{C['error'] if k == 'badgeError' else C['warn'] if k == 'badgeWarn' else C['text_muted']}'>{t}</span>" for k, t in msgs))

    def _current_mod(self):
        o = self._obj()
        if o is None or self.stack.currentRow() < 0 or self.stack.currentRow() >= len(o.mesh.modifiers):
            return o, None
        return o, o.mesh.modifiers[self.stack.currentRow()]

    def _show_params(self):
        o, m = self._current_mod()
        if self.param_form is not None:
            self.param_form.deleteLater()
            self.param_form = None
        for w in (self.up, self.down, self.enabled, self.inview, self.apply_btn, self.remove_btn):
            w.setEnabled(m is not None and not o.locked)
        if m is None:
            return
        idx = self.stack.currentRow()
        self.up.setEnabled(idx > 0)
        self.down.setEnabled(idx < len(o.mesh.modifiers) - 1)
        self.apply_btn.setEnabled(idx == 0 and not o.locked)
        self.apply_btn.setToolTip("Bake this modifier into the mesh" if idx == 0 else
                                  "Only the first modifier can be applied; move it to the top first")
        for w, v in ((self.enabled, m.enabled), (self.inview, m.show_in_viewport)):
            w.blockSignals(True)
            w.setChecked(v)
            w.blockSignals(False)

        def refs():
            return [(x.id, x.name) for x in self.doc.objects.values() if x.type == "mesh" and x.id != o.id]
        self.param_form = ParamForm(MODIFIER_SPECS[m.type], lambda n, v, oid=o.id, mid=m.id: self.host.act(
            self.ed.set_modifier, oid, mid, merge_key=f"{mid}:{n}", **{n: v}), ref_choices=refs)
        self.param_form.set_values(m.params)
        self.params_holder.addWidget(self.param_form)

    def _shading(self):
        ids = [i for i in self.s.selection.ids if self.doc.objects[i].type == "mesh"]
        if ids:
            self.host.act(self.ed.set_shading, ids, self.shading.currentData(), self.angle.value())

    def _add(self, t):
        o = self._obj()
        if o is None:
            return
        params = {}
        if t == "boolean":
            others = [i for i in self.s.selection.ids if i != o.id and self.doc.objects[i].type == "mesh"]
            if others:
                params["operand_id"] = others[0]
        mid = self.host.act(self.ed.add_modifier, o.id, t, **params)
        if mid:
            self.refresh()
            self.stack.setCurrentRow(self.stack.count() - 1)

    def _set(self, **kw):
        o, m = self._current_mod()
        if m:
            self.host.act(self.ed.set_modifier, o.id, m.id, **kw)

    def _move(self, d):
        o, m = self._current_mod()
        if m:
            new = self.stack.currentRow() + d
            if self.host.act(self.ed.move_modifier, o.id, m.id, new) is not False:
                self.stack.setCurrentRow(new)

    def _remove(self):
        o, m = self._current_mod()
        if m:
            self.host.act(self.ed.remove_modifier, o.id, m.id)

    def _apply(self):
        o, m = self._current_mod()
        if m:
            self.host.apply_modifier(o.id, m.id)


# ===================================================================== Material
class MaterialPage(Page):
    SLOT_LABELS = {"base_color_texture": "Base colour map", "emission_texture": "Emission map",
                   "roughness_texture": "Roughness map", "metallic_texture": "Metallic map",
                   "normal_texture": "Normal map"}

    def __init__(self, host):
        super().__init__(host)
        b = self.body_lay
        top = QHBoxLayout()
        self.mat = QComboBox()
        self.mat.currentIndexChanged.connect(lambda _: self._fill())
        top.addWidget(self.mat, 1)
        self.new_btn = QPushButton(icon("material"), "New")
        menu = QMenu(self)
        menu.addAction("Default material", lambda: self._new(None))
        menu.addSeparator()
        for key, p in MATERIAL_PRESETS.items():
            menu.addAction(p["label"], lambda k=key: self._new(k))
        self.new_btn.setMenu(menu)
        top.addWidget(self.new_btn)
        b.addLayout(top)
        row = QHBoxLayout()
        self.assign = QPushButton("Assign to selection")
        self.assign.clicked.connect(self._assign)
        self.dup = QPushButton(icon("duplicate"), "Duplicate")
        self.dup.clicked.connect(self._duplicate)
        self.delete = QPushButton(icon("delete"), "Delete")
        self.delete.clicked.connect(self._delete)
        for w in (self.assign, self.dup, self.delete):
            row.addWidget(w)
        b.addLayout(row)
        f = form()
        self.name = QLineEdit()
        self.name.editingFinished.connect(self._rename)
        f.addRow("Name", self.name)
        self.note = QLabel()
        self.note.setObjectName("hint")
        self.note.setWordWrap(True)
        b.addLayout(f)
        b.addWidget(self.note)
        b.addWidget(section("Surface (scene-linear values)"))
        f = form()
        self.base = ColorButton("Base colour")
        self.base.edited.connect(lambda v: self._edit("base_color", v))
        self.metal = NumField(0, 1, 3, 0.05)
        self.metal.edited.connect(lambda v: self._edit("metallic", v))
        self.rough = NumField(0, 1, 3, 0.05)
        self.rough.edited.connect(lambda v: self._edit("roughness", v))
        self.trans = NumField(0, 1, 3, 0.05)
        self.trans.edited.connect(lambda v: self._edit("transmission", v))
        self.ior = NumField(1, 4, 3, 0.01)
        self.ior.edited.connect(lambda v: self._edit("ior", v))
        self.coat = NumField(0, 1, 3, 0.05)
        self.coat.edited.connect(lambda v: self._edit("coat", v))
        self.alpha = NumField(0, 1, 3, 0.05)
        self.alpha.edited.connect(lambda v: self._edit("alpha", v))
        self.emit = ColorButton("Emission colour")
        self.emit.edited.connect(lambda v: self._edit("emission_color", v))
        self.emit_s = NumField(0, 1e5, 3, 0.5)
        self.emit_s.edited.connect(lambda v: self._edit("emission_strength", v))
        self.norm_s = NumField(0, 10, 3, 0.1)
        self.norm_s.edited.connect(lambda v: self._edit("normal_strength", v))

        def keyed(w, prop):
            r = QHBoxLayout()
            r.addWidget(w, 1)
            r.addWidget(key_button(f"Insert keyframe for {prop}", lambda _=False: self._key(prop)))
            return r
        f.addRow("Base colour", keyed(self.base, "base_color"))
        f.addRow("Metallic", keyed(self.metal, "metallic"))
        f.addRow("Roughness", keyed(self.rough, "roughness"))
        f.addRow("Transmission", self.trans)
        f.addRow("IOR", self.ior)
        f.addRow("Clear coat", self.coat)
        f.addRow("Alpha", self.alpha)
        f.addRow("Emission colour", keyed(self.emit, "emission_color"))
        f.addRow("Emission strength", keyed(self.emit_s, "emission_strength"))
        f.addRow("Normal strength", self.norm_s)
        b.addLayout(f)
        b.addWidget(section("Textures"))
        self.slot_rows = {}
        for slot, role in TEXTURE_SLOTS.items():
            row = QHBoxLayout()
            lab = QLabel()
            lab.setWordWrap(True)
            load = QPushButton(icon("texture"), "")
            load.setToolTip(f"Load a PNG/JPEG image for the {self.SLOT_LABELS[slot].lower()}")
            load.clicked.connect(lambda _=False, s=slot: self._load_tex(s))
            relink = QPushButton("Relink…")
            relink.clicked.connect(lambda _=False, s=slot: self._relink(s))
            clear = QPushButton("Clear")
            clear.clicked.connect(lambda _=False, s=slot: self._edit(s, None))
            row.addWidget(lab, 1)
            for w in (load, relink, clear):
                row.addWidget(w)
            self.slot_rows[slot] = (lab, load, relink, clear)
            b.addWidget(QLabel(self.SLOT_LABELS[slot] + (" — sRGB colour data" if role == "color" else " — Non-Color data")))
            b.addLayout(row)
        b.addWidget(section("UV mapping"))
        f = form()
        self.uvs = VecRow(-1e4, 1e4, 3, 0.1)
        self.uvs.fields[2].hide()
        self.uvo = VecRow(-1e4, 1e4, 3, 0.05)
        self.uvo.fields[2].hide()
        self.uvr = NumField(-360, 360, 1, 5, "°")
        self.uvs.edited.connect(lambda i, v: self._uv("uv_scale", i, v))
        self.uvo.edited.connect(lambda i, v: self._uv("uv_offset", i, v))
        self.uvr.edited.connect(lambda v: self._edit("uv_rotation_deg", v))
        f.addRow("Scale U/V", self.uvs)
        f.addRow("Offset U/V", self.uvo)
        f.addRow("Rotation", self.uvr)
        b.addLayout(f)
        self.refresh()

    def _current(self):
        mid = self.mat.currentData()
        return self.doc.materials.get(mid) if mid else None

    def refresh(self):
        o = self.active()
        cur = self.mat.currentData()
        prefer = None
        if o is not None and o.type == "mesh":
            prefer = next((m for m in o.mesh.material_slots if m), None)
        self.mat.blockSignals(True)
        self.mat.clear()
        for m in sorted(self.doc.materials.values(), key=lambda m: m.name.lower()):
            users = sum(1 for ob in self.doc.objects.values() if ob.mesh and m.id in ob.mesh.material_slots)
            self.mat.addItem(icon("material"), f"{m.name}  ({users} user{'s' if users != 1 else ''})", m.id)
        target = prefer or cur
        self.mat.setCurrentIndex(max(0, self.mat.findData(target)))
        self.mat.blockSignals(False)
        self.assign.setEnabled(bool(self.s.selection.ids) and self._current() is not None)
        self._fill()

    def _fill(self):
        m = self._current()
        if m is None:
            self.show_body(True)
            for w in (self.dup, self.delete, self.assign):
                w.setEnabled(False)
            self.note.setText("No materials yet — create one with New (choose a preset or the default).")
            for w in self.body.findChildren(NumField) + self.body.findChildren(ColorButton):
                w.setEnabled(False)
            for lab, load, relink, clear in self.slot_rows.values():
                lab.setText("—")
                for w in (load, relink, clear):
                    w.setEnabled(False)
            return
        self.show_body(True)
        for w in self.body.findChildren(NumField) + self.body.findChildren(ColorButton):
            w.setEnabled(True)
        self.dup.setEnabled(True)
        self.delete.setEnabled(True)
        v = m.values
        self.name.setText(m.name)
        p = MATERIAL_PRESETS.get(v.get("preset") or "")
        self.note.setText(f"From preset “{p['label']}”: {p['note']}" if p else
                          "Values are artistic choices; presets are approximate starting points, not measured data.")
        over = self.doc.animated_values(self.s.current_frame) if self.doc.tracks else {}
        g = lambda k: over.get((m.id, f"material.{k}"), v[k])
        self.base.set_linear(g("base_color"))
        self.metal.set_quiet(g("metallic"))
        self.rough.set_quiet(g("roughness"))
        self.trans.set_quiet(v["transmission"])
        self.ior.set_quiet(v["ior"])
        self.coat.set_quiet(v["coat"])
        self.alpha.set_quiet(v["alpha"])
        self.emit.set_linear(g("emission_color"))
        self.emit_s.set_quiet(g("emission_strength"))
        self.norm_s.set_quiet(v["normal_strength"])
        self.uvs.set_values(v["uv_scale"] + [0])
        self.uvo.set_values(v["uv_offset"] + [0])
        self.uvr.set_quiet(v["uv_rotation_deg"])
        status = {r["asset_id"]: r for r in self.s.asset_report()}
        for slot, (lab, load, relink, clear) in self.slot_rows.items():
            aid = v.get(slot)
            load.setEnabled(True)
            if aid and aid in self.doc.assets:
                a = self.doc.assets[aid]
                st = status.get(aid, {}).get("status", "ok")
                info = a.info
                if st == "ok":
                    lab.setText(f"{a.name} · {info.get('width', '?')}×{info.get('height', '?')} {info.get('format', '')}")
                    lab.setStyleSheet("")
                else:
                    lab.setText(f"MISSING: {a.name} ({a.path}) — renders as magenta/black checker")
                    lab.setStyleSheet(f"color: {C['error']}; font-weight: 600;")
                relink.setEnabled(st != "ok")
                clear.setEnabled(True)
            else:
                lab.setText("none")
                lab.setStyleSheet(f"color: {C['text_muted']};")
                relink.setEnabled(False)
                clear.setEnabled(False)

    def _edit(self, key, value):
        m = self._current()
        if m is None:
            return
        prop = f"material.{key}"
        if self.animated(m.id, prop):
            self.host.act(self.ed.insert_keyframe, m.id, prop, self.s.current_frame, value)
        else:
            self.host.act(self.ed.set_material, m.id, merge_key=f"{m.id}:{key}", **{key: value})

    def _uv(self, key, i, v):
        m = self._current()
        if m:
            cur = list(m.values[key])
            cur[i] = v
            self._edit(key, cur)

    def _key(self, key):
        m = self._current()
        if m:
            self.host.act(self.ed.insert_keyframe, m.id, f"material.{key}", self.s.current_frame)

    def _new(self, preset):
        name = MATERIAL_PRESETS[preset]["label"] if preset else "Material"
        mid = self.host.act(self.ed.create_material, name, preset=preset)
        if mid:
            mesh_sel = [i for i in self.s.selection.ids if self.doc.objects[i].type == "mesh"]
            if mesh_sel:
                self.host.act(self.ed.assign_material, mesh_sel, mid)
            self.refresh()
            self.mat.setCurrentIndex(self.mat.findData(mid))

    def _assign(self):
        m = self._current()
        ids = [i for i in self.s.selection.ids if self.doc.objects[i].type == "mesh"]
        if m and ids:
            self.host.act(self.ed.assign_material, ids, m.id)

    def _duplicate(self):
        m = self._current()
        if m:
            vals = {k: v for k, v in m.values.items()}
            mid = self.host.act(self.ed.create_material, m.name, **vals)
            if mid:
                self.refresh()
                self.mat.setCurrentIndex(self.mat.findData(mid))

    def _delete(self):
        m = self._current()
        if m:
            self.host.act(self.ed.delete_material, m.id)

    def _rename(self):
        m = self._current()
        if m and self.name.text().strip() and self.name.text() != m.name:
            self.host.act(self.ed.rename, "materials", m.id, self.name.text())

    def _load_tex(self, slot):
        m = self._current()
        if m is None:
            return
        path, _ = QFileDialog.getOpenFileName(self, "Load texture", "", "Images (*.png *.jpg *.jpeg)")
        if path:
            aid = self.host.act(self.s.import_texture, Path(path), "image")
            if aid:
                self._edit(slot, aid)

    def _relink(self, slot):
        m = self._current()
        if m and m.values.get(slot):
            self.host.relink_asset(m.values[slot])


# ===================================================================== Light
class LightPage(Page):
    def __init__(self, host):
        super().__init__(host)
        b = self.body_lay
        f = form()
        self.kind = QComboBox()
        for k in LIGHT_KINDS:
            self.kind.addItem(icon(f"light_{k}"), k.title(), k)
        self.kind.currentIndexChanged.connect(lambda _: self._set("kind", self.kind.currentData()))
        self.color = ColorButton("Light colour")
        self.color.edited.connect(lambda v: self._set("color", v))
        self.power = NumField(0, 1e7, 2, 10, "W")
        self.power.edited.connect(lambda v: self._set("strength" if self._kind() == "sun" else "power", v))
        self.unit = QLabel()
        self.unit.setObjectName("unit")
        self.unit.setWordWrap(True)
        self.radius = NumField(0, 100, 3, 0.01, "m")
        self.radius.edited.connect(lambda v: self._set("radius", v))
        self.spot = NumField(1, 180, 1, 1, "°")
        self.spot.edited.connect(lambda v: self._set("spot_size_deg", v))
        self.blend = NumField(0, 1, 3, 0.05)
        self.blend.edited.connect(lambda v: self._set("spot_blend", v))
        self.shape = QComboBox()
        for s_ in ("square", "rectangle", "disk", "ellipse"):
            self.shape.addItem(s_.title(), s_)
        self.shape.currentIndexChanged.connect(lambda _: self._set("area_shape", self.shape.currentData()))
        self.sx = NumField(0.001, 1000, 3, 0.05, "m")
        self.sx.edited.connect(lambda v: self._set("size_x", v))
        self.sy = NumField(0.001, 1000, 3, 0.05, "m")
        self.sy.edited.connect(lambda v: self._set("size_y", v))
        self.angle = NumField(0, 180, 3, 0.1, "°")
        self.angle.edited.connect(lambda v: self._set("sun_angle_deg", v))
        self.shadows = QCheckBox("Cast shadows")
        self.shadows.toggled.connect(lambda v: self._set("cast_shadows", v))
        r = QHBoxLayout()
        r.addWidget(self.power, 1)
        r.addWidget(key_button("Insert power keyframe", lambda: self._key("light.power")))
        rc = QHBoxLayout()
        rc.addWidget(self.color, 1)
        rc.addWidget(key_button("Insert colour keyframe", lambda: self._key("light.color")))
        self.rows = {}
        for label, w in (("Type", self.kind), ("Colour", rc), ("Power", r), ("", self.unit), ("Radius", self.radius),
                         ("Cone angle", self.spot), ("Cone blend", self.blend), ("Shape", self.shape), ("Size X", self.sx),
                         ("Size Y", self.sy), ("Angular diameter", self.angle), ("", self.shadows)):
            if isinstance(w, QHBoxLayout):
                f.addRow(label, w)
            else:
                f.addRow(label, w)
                self.rows[w] = f.labelForField(w)
        b.addLayout(f)
        row = QHBoxLayout()
        look = QPushButton(icon("look_at"), "Aim at selected")
        look.setToolTip("Point this light at another selected object (select the target, then Shift-select the light)")
        look.clicked.connect(self._aim)
        tp = QPushButton(icon("light_area"), "Three-point lighting")
        tp.setToolTip("Add key, fill and rim lights around the selection (real scene lights)")
        tp.clicked.connect(self.host.three_point)
        row.addWidget(look)
        row.addWidget(tp)
        b.addLayout(row)
        self.refresh()

    def _light(self):
        o = self.active()
        return o if o is not None and o.type == "light" else None

    def _kind(self):
        o = self._light()
        return o.light["kind"] if o else "point"

    def refresh(self):
        o = self._light()
        if o is None:
            self.show_body(False, "Select a light. Add one from the Create panel, or add three-point lighting:")
            self.placeholder.setText("Select a light to edit it. Lights are added from the Create panel; "
                                     "‘Three-point lighting’ adds key, fill and rim lights around the selection.")
            return
        self.show_body(True)
        L = o.light
        over = self.doc.animated_values(self.s.current_frame) if self.doc.tracks else {}
        k = L["kind"]
        self.kind.blockSignals(True)
        self.kind.setCurrentIndex(self.kind.findData(k))
        self.kind.blockSignals(False)
        self.color.set_linear(over.get((o.id, "light.color"), L["color"]))
        if k == "sun":
            self.power.setSuffix(" W/m²")
            self.power.set_quiet(L["strength"])
            self.unit.setText("Blender sun strength: irradiance in W/m² (Blender's radiometric unit; no lux conversion).")
        else:
            self.power.setSuffix(" W")
            self.power.set_quiet(over.get((o.id, "light.power"), L["power"]))
            self.unit.setText("Blender light power in watts (Blender's radiometric convention, not photometric lumens).")
        self.radius.set_quiet(L["radius"])
        self.spot.set_quiet(over.get((o.id, "light.spot_size_deg"), L["spot_size_deg"]))
        self.blend.set_quiet(L["spot_blend"])
        self.shape.blockSignals(True)
        self.shape.setCurrentIndex(self.shape.findData(L["area_shape"]))
        self.shape.blockSignals(False)
        self.sx.set_quiet(L["size_x"])
        self.sy.set_quiet(L["size_y"])
        self.angle.set_quiet(L["sun_angle_deg"])
        self.shadows.blockSignals(True)
        self.shadows.setChecked(L["cast_shadows"])
        self.shadows.blockSignals(False)
        vis = {self.radius: k in ("point", "spot"), self.spot: k == "spot", self.blend: k == "spot",
               self.shape: k == "area", self.sx: k == "area", self.sy: k == "area" and L["area_shape"] in ("rectangle", "ellipse"),
               self.angle: k == "sun"}
        for w, on in vis.items():
            w.setVisible(on)
            if self.rows.get(w) is not None:
                self.rows[w].setVisible(on)

    def _set(self, key, value):
        o = self._light()
        if o is None:
            return
        prop = f"light.{key}"
        if self.animated(o.id, prop):
            self.host.act(self.ed.insert_keyframe, o.id, prop, self.s.current_frame, value)
        else:
            self.host.act(self.ed.set_light, o.id, merge_key=f"{o.id}:{key}", **{key: value})

    def _key(self, prop):
        o = self._light()
        if o:
            self.host.act(self.ed.insert_keyframe, o.id, prop, self.s.current_frame)

    def _aim(self):
        o = self._light()
        others = [i for i in self.s.selection.ids if i != (o.id if o else None)]
        if o and others:
            self.host.act(self.ed.look_at, o.id, others[0])
        else:
            self.host.statusBar().showMessage("Select the target object and the light (light active) to aim it", 5000)


# ===================================================================== Camera
class CameraPage(Page):
    def __init__(self, host):
        super().__init__(host)
        b = self.body_lay
        top = QHBoxLayout()
        self.active_btn = QPushButton(icon("camera"), "Set as render camera")
        self.active_btn.clicked.connect(lambda: self.host.act(self.ed.set_active_camera, self._cam().id))
        self.through = QPushButton(icon("frame"), "Look through")
        self.through.setToolTip("Show this camera's framing in the viewport (Numpad 0)")
        self.through.clicked.connect(self._look_through)
        top.addWidget(self.active_btn)
        top.addWidget(self.through)
        b.addLayout(top)
        self.active_note = QLabel()
        self.active_note.setObjectName("hint")
        b.addWidget(self.active_note)
        f = form()
        self.proj = QComboBox()
        self.proj.addItem("Perspective", "perspective")
        self.proj.addItem("Orthographic", "orthographic")
        self.proj.currentIndexChanged.connect(lambda _: self._set(projection=self.proj.currentData()))
        self.focal = NumField(1, 5000, 1, 1, "mm")
        self.focal.edited.connect(lambda v: self._set_focal(v))
        self.sensor_w = NumField(1, 200, 2, 0.5, "mm")
        self.sensor_w.edited.connect(lambda v: self._set(sensor_width_mm=v))
        self.sensor_h = NumField(1, 200, 2, 0.5, "mm")
        self.sensor_h.edited.connect(lambda v: self._set(sensor_height_mm=v))
        self.fit = QComboBox()
        for x in ("auto", "horizontal", "vertical"):
            self.fit.addItem(x.title(), x)
        self.fit.currentIndexChanged.connect(lambda _: self._set(sensor_fit=self.fit.currentData()))
        self.fov = QLabel()
        self.fov.setObjectName("hint")
        self.ortho = NumField(0.001, 1e5, 3, 0.1, "m")
        self.ortho.edited.connect(lambda v: self._set(ortho_scale=v))
        self.clip0 = NumField(1e-5, 1e6, 4, 0.01, "m")
        self.clip0.edited.connect(lambda v: self._set(clip_start=v))
        self.clip1 = NumField(1e-4, 1e7, 1, 10, "m")
        self.clip1.edited.connect(lambda v: self._set(clip_end=v))
        rf = QHBoxLayout()
        rf.addWidget(self.focal, 1)
        rf.addWidget(key_button("Insert focal-length keyframe", lambda: self._key("camera.focal_length_mm")))
        for label, w in (("Projection", self.proj), ("Focal length", rf), ("Sensor width", self.sensor_w),
                         ("Sensor height", self.sensor_h), ("Sensor fit", self.fit), ("Field of view", self.fov),
                         ("Ortho scale", self.ortho), ("Clip start", self.clip0), ("Clip end", self.clip1)):
            f.addRow(label, w)
        b.addLayout(f)
        b.addWidget(section("Depth of field (Cycles; EEVEE approximates)"))
        f = form()
        self.dof = QCheckBox("Enabled")
        self.dof.toggled.connect(lambda v: self._set(dof={"enabled": v}))
        self.focus_obj = QComboBox()
        self.focus_obj.currentIndexChanged.connect(lambda _: None if self.focus_obj.signalsBlocked() else
                                                   self._set(dof={"focus_object_id": self.focus_obj.currentData()}))
        self.focus_d = NumField(0, 1e6, 3, 0.05, "m")
        self.focus_d.edited.connect(lambda v: self._set(dof={"focus_distance": v}))
        self.fstop = NumField(0.1, 128, 2, 0.1)
        self.fstop.edited.connect(lambda v: self._set(dof={"fstop": v}))
        for label, w in (("", self.dof), ("Focus object", self.focus_obj), ("Focus distance", self.focus_d), ("f-stop", self.fstop)):
            f.addRow(label, w)
        b.addLayout(f)
        b.addWidget(section("Framing guides (viewport camera view)"))
        g = QHBoxLayout()
        self.guides = {}
        for key, text in (("thirds", "Thirds"), ("title_safe", "Title safe"), ("action_safe", "Action safe"), ("center", "Centre")):
            cb = QCheckBox(text)
            cb.toggled.connect(lambda v, k=key: self._set(guides={k: v}))
            self.guides[key] = cb
            g.addWidget(cb)
        b.addLayout(g)
        b.addWidget(section("Placement"))
        place = []
        for text, ic, cb, tip in (("Look at selected", "look_at", self._look_at, "Aim at another selected object"),
                                  ("Align to view", "frame", self._align, "Move the camera to the current navigation view"),
                                  ("Reset", "reset", self._reset, "Default position, lens and settings")):
            btn = QPushButton(icon(ic), text)
            btn.setToolTip(tip)
            btn.clicked.connect(cb)
            place.append(btn)
        b.addLayout(grid(place))
        b.addWidget(section("Saved viewpoints"))
        self.vps = QListWidget()
        self.vps.setMaximumHeight(90)
        b.addWidget(self.vps)
        row = QHBoxLayout()
        sv = QPushButton("Save current")
        sv.clicked.connect(self._save_vp)
        ap = QPushButton("Apply")
        ap.clicked.connect(self._apply_vp)
        dl = QPushButton("Delete")
        dl.clicked.connect(self._del_vp)
        for w in (sv, ap, dl):
            row.addWidget(w)
        b.addLayout(row)
        self.refresh()

    def _cam(self):
        o = self.active()
        return o if o is not None and o.type == "camera" else None

    def refresh(self):
        o = self._cam()
        if o is None:
            cams = [x.name for x in self.doc.objects.values() if x.type == "camera"]
            act = self.doc.objects[self.doc.active_camera_id].name if self.doc.active_camera_id in self.doc.objects else "none"
            self.show_body(False, f"Select a camera to edit it. Render camera: {act}. Cameras: {', '.join(cams) or 'none'}.")
            return
        self.show_body(True)
        c = o.camera
        is_active = self.doc.active_camera_id == o.id
        self.active_btn.setEnabled(not is_active)
        self.active_note.setText("This is the render camera." if is_active else "Not the render camera — renders use "
                                 f"{self.doc.objects[self.doc.active_camera_id].name if self.doc.active_camera_id in self.doc.objects else 'no camera'}.")
        self.through.setEnabled(is_active)
        self.proj.blockSignals(True)
        self.proj.setCurrentIndex(self.proj.findData(c["projection"]))
        self.proj.blockSignals(False)
        over = self.doc.animated_values(self.s.current_frame) if self.doc.tracks else {}
        fl = over.get((o.id, "camera.focal_length_mm"), c["focal_length_mm"])
        self.focal.set_quiet(fl)
        self.sensor_w.set_quiet(c["sensor_width_mm"])
        self.sensor_h.set_quiet(c["sensor_height_mm"])
        self.fit.blockSignals(True)
        self.fit.setCurrentIndex(self.fit.findData(c["sensor_fit"]))
        self.fit.blockSignals(False)
        r = self.doc.render
        fx, fy = math3d.camera_fov(fl, c["sensor_width_mm"], c["sensor_height_mm"], c["sensor_fit"],
                                   r["resolution_x"] / r["resolution_y"])
        self.fov.setText(f"{math.degrees(fx):.1f}° horizontal × {math.degrees(fy):.1f}° vertical at {r['resolution_x']}×{r['resolution_y']}")
        persp = c["projection"] == "perspective"
        for w in (self.focal, self.sensor_w, self.sensor_h, self.fit):
            w.setEnabled(persp)
        self.ortho.setEnabled(not persp)
        self.ortho.set_quiet(c["ortho_scale"])
        self.clip0.set_quiet(c["clip_start"])
        self.clip1.set_quiet(c["clip_end"])
        d = c["dof"]
        self.dof.blockSignals(True)
        self.dof.setChecked(d["enabled"])
        self.dof.blockSignals(False)
        self.focus_obj.blockSignals(True)
        self.focus_obj.clear()
        self.focus_obj.addItem("— use distance —", None)
        for x in self.doc.objects.values():
            if x.id != o.id:
                self.focus_obj.addItem(x.name, x.id)
        self.focus_obj.setCurrentIndex(max(0, self.focus_obj.findData(d["focus_object_id"])))
        self.focus_obj.blockSignals(False)
        self.focus_d.set_quiet(d["focus_distance"])
        self.fstop.set_quiet(d["fstop"])
        for w in (self.focus_obj, self.focus_d, self.fstop):
            w.setEnabled(d["enabled"])
        for k, cb in self.guides.items():
            cb.blockSignals(True)
            cb.setChecked(c["guides"][k])
            cb.blockSignals(False)
        self.vps.clear()
        for vp in self.doc.viewpoints.values():
            if vp.camera_id == o.id:
                it = QListWidgetItem(f"{vp.name}  ·  {vp.focal_length_mm:.0f} mm")
                it.setData(Qt.UserRole, vp.id)
                self.vps.addItem(it)

    def _set(self, **kw):
        o = self._cam()
        if o:
            self.host.act(self.ed.set_camera, o.id, merge_key=f"{o.id}:{','.join(kw)}", **kw)

    def _set_focal(self, v):
        o = self._cam()
        if o and self.animated(o.id, "camera.focal_length_mm"):
            self.host.act(self.ed.insert_keyframe, o.id, "camera.focal_length_mm", self.s.current_frame, v)
        else:
            self._set(focal_length_mm=v)

    def _key(self, prop):
        o = self._cam()
        if o:
            self.host.act(self.ed.insert_keyframe, o.id, prop, self.s.current_frame)

    def _look_through(self):
        self.host.viewport.toggle_camera_view()

    def _look_at(self):
        o = self._cam()
        others = [i for i in self.s.selection.ids if o and i != o.id]
        if o and others:
            self.host.act(self.ed.look_at, o.id, others[0])
        else:
            self.host.statusBar().showMessage("Select the target and the camera (camera active) to aim it", 5000)

    def _align(self):
        o = self._cam()
        if o:
            vc = self.host.viewport.cam
            fy = math.radians(vc.fov_y_deg)
            r = self.doc.render
            aspect = r["resolution_x"] / r["resolution_y"]
            fx = 2 * math.atan(math.tan(fy / 2) * aspect)
            focal = o.camera["sensor_width_mm"] / (2 * math.tan(fx / 2))
            self.host.act(self.ed.align_camera_to_view, o.id, list(vc.eye()), list(vc.euler()), focal)

    def _reset(self):
        o = self._cam()
        if o:
            self.host.act(self.ed.reset_camera, o.id)

    def _save_vp(self):
        o = self._cam()
        if o:
            name, ok = QInputDialog.getText(self, "Save viewpoint", "Name:", text=f"View {len(self.doc.viewpoints) + 1}")
            if ok and name.strip():
                self.host.act(self.ed.save_viewpoint, o.id, name.strip())

    def _apply_vp(self):
        it = self.vps.currentItem()
        if it:
            self.host.act(self.ed.apply_viewpoint, it.data(Qt.UserRole))

    def _del_vp(self):
        it = self.vps.currentItem()
        if it:
            self.host.act(self.ed.delete_viewpoint, it.data(Qt.UserRole))


# ===================================================================== World
class WorldPage(Page):
    def __init__(self, host):
        super().__init__(host)
        b = self.body_lay
        f = form()
        self.mode = QComboBox()
        self.mode.addItem("Colour", "color")
        self.mode.addItem("Environment image", "environment")
        self.mode.currentIndexChanged.connect(lambda _: self._set(mode=self.mode.currentData()))
        self.color = ColorButton("Background")
        self.color.edited.connect(lambda v: self._set(color=v))
        self.strength = NumField(0, 1e4, 3, 0.1)
        self.strength.edited.connect(lambda v: self._edit_strength(v))
        self.rot = NumField(-360, 360, 1, 5, "°")
        self.rot.edited.connect(lambda v: self._set(rotation_deg=v))
        self.cam_vis = QCheckBox("Visible to camera (Cycles)")
        self.cam_vis.toggled.connect(lambda v: self._set(visible_to_camera=v))
        rs = QHBoxLayout()
        rs.addWidget(self.strength, 1)
        rs.addWidget(key_button("Insert world strength keyframe",
                                lambda: self.host.act(self.ed.insert_keyframe, "world", "world.strength", self.s.current_frame)))
        for label, w in (("Mode", self.mode), ("Colour", self.color), ("Strength", rs), ("Rotation", self.rot),
                         ("", self.cam_vis)):
            f.addRow(label, w)
        b.addLayout(f)
        b.addWidget(section("Environment image"))
        self.env_label = QLabel()
        self.env_label.setWordWrap(True)
        b.addWidget(self.env_label)
        row = QHBoxLayout()
        load = QPushButton(icon("world"), "Load HDR/EXR/PNG…")
        load.clicked.connect(self._load)
        self.relink_btn = QPushButton("Relink…")
        self.relink_btn.clicked.connect(lambda: self.host.relink_asset(self.doc.world["environment_asset_id"]))
        row.addWidget(load)
        row.addWidget(self.relink_btn)
        b.addLayout(row)
        note = QLabel("Use only environment images you are licensed to use; the licence note is stored with the asset.")
        note.setObjectName("hint")
        note.setWordWrap(True)
        b.addWidget(note)
        self.refresh()

    def refresh(self):
        self.show_body(True)
        w = self.doc.world
        self.mode.blockSignals(True)
        self.mode.setCurrentIndex(self.mode.findData(w["mode"]))
        self.mode.blockSignals(False)
        self.color.set_linear(w["color"])
        over = self.doc.animated_values(self.s.current_frame) if self.doc.tracks else {}
        self.strength.set_quiet(over.get(("world", "world.strength"), w["strength"]))
        self.rot.set_quiet(w["rotation_deg"])
        self.cam_vis.blockSignals(True)
        self.cam_vis.setChecked(w["visible_to_camera"])
        self.cam_vis.blockSignals(False)
        aid = w["environment_asset_id"]
        if aid and aid in self.doc.assets:
            a = self.doc.assets[aid]
            st = next((r["status"] for r in self.s.asset_report() if r["asset_id"] == aid), "ok")
            lic = f" · licence: {a.licence}" if a.licence else " · licence: (not recorded)"
            if st == "ok":
                self.env_label.setText(f"{a.name} · {a.info.get('width')}×{a.info.get('height')} {a.info.get('format')}{lic}")
                self.env_label.setStyleSheet("")
            else:
                self.env_label.setText(f"MISSING: {a.name} ({a.path}) — the world falls back to its colour")
                self.env_label.setStyleSheet(f"color: {C['error']}; font-weight: 600;")
            self.relink_btn.setEnabled(st != "ok")
        else:
            self.env_label.setText("No environment image assigned.")
            self.env_label.setStyleSheet(f"color: {C['text_muted']};")
            self.relink_btn.setEnabled(False)

    def _set(self, **kw):
        self.host.act(self.ed.set_world, merge_key=f"world:{','.join(kw)}", **kw)

    def _edit_strength(self, v):
        if self.doc.find_track("world", "world.strength"):
            self.host.act(self.ed.insert_keyframe, "world", "world.strength", self.s.current_frame, v)
        else:
            self._set(strength=v)

    def _load(self):
        path, _ = QFileDialog.getOpenFileName(self, "Environment image", "", "Images (*.hdr *.exr *.png *.jpg *.jpeg)")
        if not path:
            return
        lic, ok = QInputDialog.getText(self, "Licence", "Licence / source of this image (stored with the project):")
        if not ok:
            return
        aid = self.host.act(self.s.import_texture, Path(path), "environment", lic.strip())
        if aid:
            self._set(environment_asset_id=aid, mode="environment")


# ===================================================================== Render
class RenderPage(Page):
    def __init__(self, host):
        super().__init__(host)
        b = self.body_lay
        b.addWidget(section("Output"))
        pres = []
        for text, (w, h) in (("HD 1280×720", (1280, 720)), ("Full HD", (1920, 1080)), ("4K UHD", (3840, 2160)),
                             ("Square 1080", (1080, 1080))):
            btn = QPushButton(text)
            btn.clicked.connect(lambda _=False, w=w, h=h: self.host.act(self.ed.set_render, resolution_x=w, resolution_y=h))
            pres.append(btn)
        b.addLayout(grid(pres))
        spec = {k: RENDER_SPEC[k] for k in ("resolution_x", "resolution_y", "percentage", "final_engine", "final_samples",
                                            "denoise", "transparent_background", "still_format", "sequence_format",
                                            "png_color_depth", "exr_codec", "exr_color_depth", "output_dir")}
        self.out_form = ParamForm(spec, self._set, labels={"final_engine": "Final engine", "png_color_depth": "PNG bit depth",
                                                           "exr_color_depth": "EXR bits (half/float)",
                                                           "still_format": "Still format", "sequence_format": "Sequence format",
                                                           "output_dir": "Output folder (in project)"})
        b.addWidget(self.out_form)
        b.addWidget(section("Fast preview"))
        self.prev_form = ParamForm({k: RENDER_SPEC[k] for k in ("preview_engine", "preview_samples", "preview_percentage")},
                                   self._set, labels={"preview_engine": "Preview engine"})
        b.addWidget(self.prev_form)
        self.engine_note = QLabel()
        self.engine_note.setObjectName("hint")
        self.engine_note.setWordWrap(True)
        b.addWidget(self.engine_note)
        b.addWidget(section("Colour management"))
        self.cm_form = ParamForm({k: RENDER_SPEC[k] for k in ("view_transform", "exposure", "gamma")}, self._set)
        b.addWidget(self.cm_form)
        cm = QLabel("Renders use Blender's sRGB display with the chosen view transform. PNG/JPEG/MP4 are display-referred; "
                    "OpenEXR stores scene-linear Rec.709 data without the view transform.")
        cm.setObjectName("hint")
        cm.setWordWrap(True)
        b.addWidget(cm)
        b.addWidget(section("Timeline & frame rate"))
        f = form()
        self.fstart = IntField(0, 1_000_000)
        self.fend = IntField(0, 1_000_000)
        self.fstart.edited.connect(lambda v: self.host.act(self.ed.set_timeline, frame_start=v))
        self.fend.edited.connect(lambda v: self.host.act(self.ed.set_timeline, frame_end=v))
        self.rate = QComboBox()
        for name, (n, d) in COMMON_RATES.items():
            self.rate.addItem(f"{name} fps  ({n}/{d})", (n, d))
        self.rate.currentIndexChanged.connect(self._rate)
        self.dur = QLabel()
        self.dur.setObjectName("hint")
        f.addRow("Start frame", self.fstart)
        f.addRow("End frame", self.fend)
        f.addRow("Frame rate", self.rate)
        f.addRow("", self.dur)
        b.addLayout(f)
        b.addWidget(section("Video (MP4)"))
        f = form()
        self.crf = IntField(0, 51)
        self.crf.edited.connect(lambda v: self._set("video_crf", v))
        self.use_bg = QCheckBox("Background for alpha")
        self.use_bg.setToolTip("MP4 cannot store alpha: frames rendered with a transparent background are composited "
                               "over this colour when assembling the video. Required for transparent renders.")
        self.use_bg.toggled.connect(lambda v: self._set("video_background", self.bg.linear() if v else None))
        self.bg = ColorButton("Video background")
        self.bg.edited.connect(lambda v: self._set("video_background", v))
        f.addRow("Quality (CRF)", self.crf)
        f.addRow("", self.use_bg)
        f.addRow("Background", self.bg)
        b.addLayout(f)
        self.refresh()

    def refresh(self):
        self.show_body(True)
        r = self.doc.render
        self.out_form.set_values(r)
        self.prev_form.set_values(r)
        self.cm_form.set_values(r)
        caps = self.s.engine.capabilities if self.s.engine else {}
        probe = self.s.engine.engine_probe if self.s.engine else {}
        ev = probe.get("eevee")
        self.engine_note.setText(
            "Preview ‘auto’ uses EEVEE when a probe in a disposable worker succeeded, otherwise low-sample Cycles "
            f"with denoising. EEVEE probe: {'available' if ev and ev.get('available') else 'unavailable — ' + ev['reason'] if ev else 'not run'}.")
        tl = self.doc.timeline
        self.fstart.set_quiet(tl["frame_start"])
        self.fend.set_quiet(tl["frame_end"])
        self.rate.blockSignals(True)
        idx = self.rate.findData((tl["fps_num"], tl["fps_den"]))
        if idx < 0:
            self.rate.addItem(f"{tl['fps_num']}/{tl['fps_den']} fps", (tl["fps_num"], tl["fps_den"]))
            idx = self.rate.count() - 1
        self.rate.setCurrentIndex(idx)
        self.rate.blockSignals(False)
        frames = tl["frame_end"] - tl["frame_start"] + 1
        self.dur.setText(f"{frames} frames = {frames * tl['fps_den'] / tl['fps_num']:.3f} s")
        self.crf.set_quiet(r["video_crf"])
        self.use_bg.blockSignals(True)
        self.use_bg.setChecked(r["video_background"] is not None)
        self.use_bg.blockSignals(False)
        self.bg.setEnabled(r["video_background"] is not None)
        if r["video_background"] is not None:
            self.bg.set_linear(r["video_background"])

    def _set(self, name, value):
        self.host.act(self.ed.set_render, merge_key=f"render:{name}", **{name: value})

    def _rate(self, _i):
        n, d = self.rate.currentData()
        self.host.act(self.ed.set_timeline, fps_num=n, fps_den=d)


class PropertiesPanel(QTabWidget):
    PAGES = (("Object", ObjectPage, "cube"), ("Modifiers", ModifiersPage, "bevel"), ("Material", MaterialPage, "material"),
             ("Light", LightPage, "light_point"), ("Camera", CameraPage, "camera"), ("World", WorldPage, "world"),
             ("Render", RenderPage, "render_still"))

    def __init__(self, host):
        super().__init__()
        self.setDocumentMode(True)
        self.setUsesScrollButtons(True)
        self.pages = {}
        for name, cls, ic in self.PAGES:
            page = cls(host)
            self.pages[name] = page
            self.addTab(scroll(page), icon(ic), name)
        self.currentChanged.connect(lambda _: self.refresh())
        for cb in self.findChildren(QComboBox):          # compact combos so pages fit narrow docks
            cb.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
            cb.setMinimumContentsLength(8)

    def show_page(self, name: str):
        idx = [p[0] for p in self.PAGES].index(name)
        self.setCurrentIndex(idx)

    def refresh(self):
        name = self.PAGES[self.currentIndex()][0]
        self.pages[name].refresh()

    def refresh_all(self):
        for p in self.pages.values():
            p.refresh()

    def auto_page_for(self, obj):
        """Follow the selection to the most relevant page (Layout workspace)."""
        if obj is None:
            return
        cur = self.PAGES[self.currentIndex()][0]
        if obj.type == "light" and cur in ("Camera", "Material", "Modifiers"):
            self.show_page("Light")
        elif obj.type == "camera" and cur in ("Light", "Material", "Modifiers"):
            self.show_page("Camera")
        elif obj.type == "mesh" and cur in ("Light", "Camera"):
            self.show_page("Object")
