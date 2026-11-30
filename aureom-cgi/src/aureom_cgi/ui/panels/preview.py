"""Rendered preview: engine output shown as an image. This is *not* an
interactive viewport — it is a rendered still of one frame, labelled with the
engine, samples, frame and the scene revision it was rendered from."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLabel, QPushButton, QScrollArea, QSizePolicy, QVBoxLayout, QWidget

from ..icons import icon
from ..theme import C


class ImageLabel(QLabel):
    def __init__(self):
        super().__init__()
        self._pm = None
        self.setAlignment(Qt.AlignCenter)
        self.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Ignored)
        self.setStyleSheet(f"background: {C['bg0']};")

    def set_pixmap(self, pm):
        self._pm = pm
        self._apply()

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self._apply()

    def _apply(self):
        if self._pm is None or self._pm.isNull():
            return
        dpr = self.devicePixelRatioF()
        pm = self._pm.scaled(self.size() * dpr, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        pm.setDevicePixelRatio(dpr)
        self.setPixmap(pm)


class PreviewPanel(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.s = host.session
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setStyleSheet(f"background: {C['bg1']}; border-bottom: 1px solid {C['line']};")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(8, 4, 8, 4)
        self.title = QLabel("Rendered preview — not interactive (engine output image)")
        self.title.setStyleSheet(f"color: {C['text']}; font-weight: 600;")
        bl.addWidget(self.title)
        bl.addStretch(1)
        self.auto = QCheckBox("Re-render after edits")
        self.auto.setToolTip("Queue a new fast preview a moment after each change (latest change wins)")
        bl.addWidget(self.auto)
        self.btn = QPushButton(icon("preview"), "Render preview  F9")
        self.btn.setObjectName("primary")
        self.btn.clicked.connect(host.render_preview)
        bl.addWidget(self.btn)
        lay.addWidget(bar)
        self.image = ImageLabel()
        self.image.setText("No preview yet. Press “Render preview” to render the current frame through the active "
                           "scene camera with the fast preview settings.")
        self.image.setStyleSheet(f"background: {C['bg0']}; color: {C['text_muted']};")
        self.image.setWordWrap(True)
        lay.addWidget(self.image, 1)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setStyleSheet(f"background: {C['bg1']}; padding: 4px 8px; border-top: 1px solid {C['line']};")
        lay.addWidget(self.status)
        self.meta = None

    def show_result(self, result: dict):
        self.meta = result
        pm = QPixmap(result["path"])
        if pm.isNull():
            self.status.setText(f"Preview file could not be read: {result['path']}")
            return
        self.image.set_pixmap(pm)
        self.refresh_status()

    def show_busy(self, text: str):
        self.status.setText(text)

    def refresh_status(self):
        m = self.meta
        if not m:
            return
        current = m["revision"] == self.s.doc.revision
        state = (f"<span style='color:{C['ok']}'>matches the current scene (revision {m['revision']})</span>" if current else
                 f"<span style='color:{C['warn']}'>out of date — rendered from revision {m['revision']}, scene is now "
                 f"{self.s.doc.revision}</span>")
        diags = m.get("diagnostics", [])
        dtext = "".join(f"<br><span style='color:{C['error'] if d['severity'] == 'error' else C['warn']}'>"
                        f"{d['severity']}: {d['message']}</span>" for d in diags if d["severity"] in ("error", "warning"))
        self.status.setText(f"{m['engine'].upper()} · {m['samples']} samples · {m['width']}×{m['height']} · frame "
                            f"{m['frame']} · {m['seconds']:.2f} s · {state}{dtext}")
