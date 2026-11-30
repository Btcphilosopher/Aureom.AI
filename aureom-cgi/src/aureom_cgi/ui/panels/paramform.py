"""Generic editor for a ``Param`` specification (modifiers, primitives,
render settings)."""
from __future__ import annotations

from typing import Callable

from PySide6.QtWidgets import QCheckBox, QComboBox, QFormLayout, QLabel, QLineEdit, QWidget

from ...core.params import Param
from ..widgets import ColorButton, IntField, NumField, form

ENUM_LABELS = {
    "catmull_clark": "Catmull–Clark", "simple": "Simple", "difference": "Difference", "union": "Union",
    "intersect": "Intersect", "exact": "Exact", "fast": "Fast", "none": "None", "angle": "Angle", "edges": "Edges",
    "vertices": "Vertices",
}


class ParamForm(QWidget):
    def __init__(self, spec: dict[str, Param], on_change: Callable[[str, object], None],
                 ref_choices: Callable[[], list[tuple[str, str]]] | None = None, labels: dict | None = None, parent=None):
        super().__init__(parent)
        self.spec, self.on_change = spec, on_change
        self.ref_choices = ref_choices or (lambda: [])
        self.widgets = {}
        lay: QFormLayout = form()
        self.setLayout(lay)
        for name, p in spec.items():
            label = (labels or {}).get(name) or p.label or name.replace("_", " ").capitalize()
            if p.kind == "float":
                w = NumField(p.min if p.min is not None else -1e9, p.max if p.max is not None else 1e9,
                             3 if (p.max or 10) <= 100 else 2, 0.01 if (p.max or 10) <= 10 else 1.0, p.unit)
                w.edited.connect(lambda v, n=name: self.on_change(n, v))
            elif p.kind == "int":
                w = IntField(int(p.min if p.min is not None else -10**9), int(p.max if p.max is not None else 10**9), p.unit)
                w.edited.connect(lambda v, n=name: self.on_change(n, v))
            elif p.kind == "bool":
                w = QCheckBox()
                w.toggled.connect(lambda v, n=name: self.on_change(n, bool(v)))
            elif p.kind == "enum":
                w = QComboBox()
                for c in p.choices:
                    w.addItem(ENUM_LABELS.get(c, c), c)
                w.currentIndexChanged.connect(lambda i, n=name, w=w: self.on_change(n, w.itemData(i)))
            elif p.kind in ("ref", "optional_ref"):
                w = QComboBox()
                w.currentIndexChanged.connect(lambda i, n=name, w=w: None if w.signalsBlocked() else self.on_change(n, w.itemData(i)))
            elif p.kind == "color":
                w = ColorButton(label)
                w.edited.connect(lambda v, n=name: self.on_change(n, v))
            elif p.kind == "str":
                w = QLineEdit()
                w.editingFinished.connect(lambda n=name, w=w: self.on_change(n, w.text().strip()) if w.isModified() else None)
            else:
                w = QLabel("—")
            if isinstance(w, QComboBox):
                w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                w.setMinimumContentsLength(6)
            w.setMinimumWidth(40)
            self.widgets[name] = w
            lay.addRow(label, w)

    def set_values(self, values: dict):
        for name, w in self.widgets.items():
            v = values.get(name)
            w.blockSignals(True)
            if isinstance(w, (NumField, IntField)):
                w.set_quiet(v if v is not None else 0)
            elif isinstance(w, QCheckBox):
                w.setChecked(bool(v))
            elif isinstance(w, QComboBox):
                p = self.spec[name]
                if p.kind in ("ref", "optional_ref"):
                    w.clear()
                    w.addItem("— none —", None)
                    for key, text in self.ref_choices():
                        w.addItem(text, key)
                idx = w.findData(v)
                w.setCurrentIndex(max(0, idx))
            elif isinstance(w, ColorButton) and v is not None:
                w.set_linear(v)
            elif isinstance(w, QLineEdit):
                w.setText("" if v is None else str(v))
                w.setModified(False)
            w.blockSignals(False)
