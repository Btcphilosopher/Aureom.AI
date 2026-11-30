"""Reusable form widgets: numeric fields grouped into undo gestures, vector
rows, colour buttons (sRGB display ↔ scene-linear storage)."""
from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (QAbstractSpinBox, QColorDialog, QDoubleSpinBox, QFormLayout, QFrame, QHBoxLayout, QLabel,
                               QPushButton, QSpinBox, QWidget)

from ..core.imageio import linear_to_srgb, srgb_to_linear
from .theme import C


class NumField(QDoubleSpinBox):
    """Double spin box with drag/arrow edits merged into one undoable step.

    ``edited(value)`` fires on every committed change; ``gesture(bool)`` marks
    the beginning/end of a continuous adjustment (arrow keys held, wheel)."""
    edited = Signal(float)

    def __init__(self, lo=-1e6, hi=1e6, decimals=3, step=0.1, suffix="", parent=None):
        super().__init__(parent)
        self.setRange(lo, hi)
        self.setDecimals(decimals)
        self.setSingleStep(step)
        self.setKeyboardTracking(False)
        self.setAccelerated(True)
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if suffix:
            self.setSuffix(f" {suffix}")
        self._quiet = False
        self.valueChanged.connect(self._changed)
        self.setMinimumWidth(48)

    def _changed(self, v):
        if not self._quiet:
            self.edited.emit(float(v))

    def set_quiet(self, v):
        if self.hasFocus() and abs(self.value() - v) < 10 ** -self.decimals():
            return
        self._quiet = True
        self.setValue(v)
        self._quiet = False


class IntField(QSpinBox):
    edited = Signal(int)

    def __init__(self, lo=0, hi=1_000_000, suffix="", parent=None):
        super().__init__(parent)
        self.setRange(lo, hi)
        self.setKeyboardTracking(False)
        self.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        if suffix:
            self.setSuffix(f" {suffix}")
        self._quiet = False
        self.valueChanged.connect(lambda v: None if self._quiet else self.edited.emit(int(v)))

    def set_quiet(self, v):
        self._quiet = True
        self.setValue(int(v))
        self._quiet = False


class VecRow(QWidget):
    """Three NumFields (X/Y/Z) with coloured axis labels."""
    edited = Signal(int, float)

    def __init__(self, lo=-1e6, hi=1e6, decimals=3, step=0.1, suffix="", parent=None):
        super().__init__(parent)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(4)
        self.fields = []
        for i, axis in enumerate("XYZ"):
            lab = QLabel(axis)
            lab.setStyleSheet(f"color: {C['axis_' + axis.lower()]}; font-weight: 700;")
            lab.setFixedWidth(10)
            f = NumField(lo, hi, decimals, step, suffix)
            f.edited.connect(lambda v, i=i: self.edited.emit(i, v))
            lay.addWidget(lab)
            lay.addWidget(f, 1)
            self.fields.append(f)

    def set_values(self, vals):
        for f, v in zip(self.fields, vals):
            f.set_quiet(float(v))

    def values(self):
        return [f.value() for f in self.fields]

    def setEnabled(self, e):
        super().setEnabled(e)


class ColorButton(QPushButton):
    """Shows/edits a scene-linear colour through an sRGB display swatch."""
    edited = Signal(list)

    def __init__(self, title="Colour", parent=None):
        super().__init__(parent)
        self.title = title
        self._linear = [0.8, 0.8, 0.8]
        self.setFixedHeight(24)
        self.setMinimumWidth(70)
        self.clicked.connect(self._pick)
        self._refresh()

    def set_linear(self, rgb):
        self._linear = [float(c) for c in rgb]
        self._refresh()

    def linear(self):
        return list(self._linear)

    def _display(self) -> QColor:
        s = [max(0, min(255, round(linear_to_srgb(min(c, 1.0)) * 255))) for c in self._linear]
        return QColor(*s)

    def _refresh(self):
        q = self._display()
        hi = max(self._linear) > 1.0
        txt = "#{:02X}{:02X}{:02X}".format(q.red(), q.green(), q.blue()) + ("  HDR" if hi else "")
        fg = "#111" if q.lightness() > 140 else "#eee"
        self.setText(txt)
        self.setStyleSheet(f"QPushButton {{ background: {q.name()}; color: {fg}; border: 1px solid {C['line']};"
                           f" border-radius: 4px; font-family: monospace; font-size: 8.5pt; }}")
        self.setToolTip("Stored as scene-linear Rec.709: " + ", ".join(f"{c:.4f}" for c in self._linear) +
                        "\nThe swatch shows the sRGB display encoding.")

    def _pick(self):
        c = QColorDialog.getColor(self._display(), self, self.title)
        if c.isValid():
            self._linear = [round(srgb_to_linear(v), 6) for v in (c.redF(), c.greenF(), c.blueF())]
            self._refresh()
            self.edited.emit(self.linear())


def section(text: str) -> QLabel:
    lab = QLabel(text)
    lab.setObjectName("sectionTitle")
    return lab


def hline() -> QFrame:
    f = QFrame()
    f.setFrameShape(QFrame.HLine)
    f.setStyleSheet(f"color: {C['line']};")
    return f


def form() -> QFormLayout:
    f = QFormLayout()
    f.setContentsMargins(4, 2, 4, 2)
    f.setHorizontalSpacing(10)
    f.setVerticalSpacing(5)
    f.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
    f.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
    return f
