"""Dialogs: engine setup, import report, recovery, missing assets,
procedural tools, video export."""
from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDialogButtonBox, QFileDialog, QHBoxLayout, QHeaderView,
                               QLabel, QLineEdit, QListWidget, QListWidgetItem, QPushButton, QTableWidget,
                               QTableWidgetItem, QVBoxLayout, QWidget)

from ..core import procedural
from ..engine.config import EngineConfig, TESTED_BLENDER, load_settings, save_settings
from .icons import icon
from .panels.paramform import ParamForm
from .theme import C
from .widgets import ColorButton, IntField, form


class EngineDialog(QDialog):
    def __init__(self, parent, current: EngineConfig | None, info: dict | None, error: str | None):
        super().__init__(parent)
        self.setWindowTitle("Engine — Blender")
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        intro = QLabel(
            "AUREOM CGI drives Blender as a separate engine process (never inside this application). Choose an "
            "official Blender executable, or a dedicated Python interpreter that has the Blender Foundation's "
            f"<i>bpy</i> package installed. Tested: Blender {' and '.join(TESTED_BLENDER)}.")
        intro.setWordWrap(True)
        lay.addWidget(intro)
        f = form()
        self.kind = QComboBox()
        self.kind.addItem("Blender executable", "blender")
        self.kind.addItem("bpy Python interpreter", "bpy")
        self.path = QLineEdit(current.path if current else "")
        if current:
            self.kind.setCurrentIndex(self.kind.findData(current.kind))
        browse = QPushButton(icon("folder"), "Browse…")
        browse.clicked.connect(self._browse)
        row = QHBoxLayout()
        row.addWidget(self.path, 1)
        row.addWidget(browse)
        f.addRow("Kind", self.kind)
        f.addRow("Path", row)
        lay.addLayout(f)
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextSelectableByMouse)
        if info:
            caps = info.get("capabilities", {})
            self.status.setText(f"<b style='color:{C['ok']}'>Running:</b> Blender {info['blender_version_string']} · "
                                f"Python {info['python_version']} · engines {', '.join(caps.get('render_engines_selectable', []))} · "
                                f"OIDN {'yes' if caps.get('denoise_oidn') else 'no'} · script auto-execution "
                                f"{'ON' if caps.get('autoexec_scripts') else 'disabled'}")
        elif error:
            self.status.setText(f"<b style='color:{C['error']}'>Engine unavailable:</b> {error}")
        else:
            self.status.setText("No engine configured.")
        lay.addWidget(self.status)
        bb = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._save)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.result_config = None

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Engine executable")
        if p:
            self.path.setText(p)
            if Path(p).name.lower().startswith("python"):
                self.kind.setCurrentIndex(self.kind.findData("bpy"))

    def _save(self):
        p = self.path.text().strip()
        if not p or not Path(p).exists():
            self.status.setText(f"<b style='color:{C['error']}'>Path does not exist.</b>")
            return
        s = load_settings()
        s["engine"] = {"kind": self.kind.currentData(), "path": p}
        save_settings(s)
        self.result_config = EngineConfig(self.kind.currentData(), p, source="settings")
        self.accept()


class DiagnosticsDialog(QDialog):
    def __init__(self, parent, title: str, summary: str, diagnostics: list, extra: list[str] | None = None, ok: bool = True):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(760, 420)
        lay = QVBoxLayout(self)
        head = QLabel(summary)
        head.setWordWrap(True)
        head.setStyleSheet(f"color: {C['ok'] if ok else C['error']}; font-weight: 600;")
        lay.addWidget(head)
        for e in extra or []:
            lab = QLabel(e)
            lab.setWordWrap(True)
            lab.setObjectName("hint")
            lay.addWidget(lab)
        t = QTableWidget(len(diagnostics), 3)
        t.setHorizontalHeaderLabels(["Severity", "Code", "Message"])
        t.horizontalHeader().setSectionResizeMode(2, QHeaderView.Stretch)
        t.verticalHeader().hide()
        for i, d in enumerate(diagnostics):
            sev = d.get("severity", "info")
            it = QTableWidgetItem(sev)
            it.setForeground({"error": Qt.red, "warning": Qt.yellow}.get(sev, Qt.lightGray))
            t.setItem(i, 0, it)
            t.setItem(i, 1, QTableWidgetItem(d.get("code", "")))
            t.setItem(i, 2, QTableWidgetItem(d.get("message", "")))
        t.resizeRowsToContents()
        lay.addWidget(t)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.accept)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)


class RecoveryDialog(QDialog):
    def __init__(self, parent, candidates):
        super().__init__(parent)
        self.setWindowTitle("Recover unsaved work")
        self.setMinimumWidth(680)
        lay = QVBoxLayout(self)
        lab = QLabel("AUREOM CGI did not close normally last time. These autosaves contain work that is newer than "
                     "the last explicit save:")
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.list = QListWidget()
        for c in candidates:
            it = QListWidgetItem(icon("save"), c.describe())
            it.setData(Qt.UserRole, c)
            self.list.addItem(it)
        self.list.setCurrentRow(0)
        lay.addWidget(self.list)
        row = QHBoxLayout()
        self.recover = QPushButton(icon("check"), "Recover selected")
        self.recover.setObjectName("primary")
        self.discard = QPushButton("Discard selected")
        self.later = QPushButton("Decide later")
        row.addWidget(self.recover)
        row.addWidget(self.discard)
        row.addStretch(1)
        row.addWidget(self.later)
        lay.addLayout(row)
        self.choice = None
        self.recover.clicked.connect(lambda: self._done("recover"))
        self.discard.clicked.connect(lambda: self._done("discard"))
        self.later.clicked.connect(self.reject)

    def _done(self, what):
        it = self.list.currentItem()
        if it:
            self.choice = (what, it.data(Qt.UserRole))
            self.accept()


class MissingAssetsDialog(QDialog):
    def __init__(self, parent, host):
        super().__init__(parent)
        self.host = host
        self.setWindowTitle("Assets")
        self.resize(820, 380)
        lay = QVBoxLayout(self)
        self.t = QTableWidget(0, 5)
        self.t.setHorizontalHeaderLabels(["Status", "Asset", "Kind", "Path", "Used by"])
        self.t.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.t.verticalHeader().hide()
        self.t.setSelectionBehavior(QTableWidget.SelectRows)
        lay.addWidget(self.t)
        row = QHBoxLayout()
        relink = QPushButton("Relink selected…")
        relink.clicked.connect(self._relink)
        search = QPushButton("Search folder for missing files…")
        search.clicked.connect(self._search)
        row.addWidget(relink)
        row.addWidget(search)
        row.addStretch(1)
        close = QPushButton("Close")
        close.clicked.connect(self.accept)
        row.addWidget(close)
        lay.addLayout(row)
        self.fill()

    def fill(self):
        rep = self.host.session.asset_report()
        self.t.setRowCount(len(rep))
        for i, r in enumerate(rep):
            st = QTableWidgetItem(r["status"].upper())
            st.setForeground(Qt.red if r["status"] != "ok" else Qt.green)
            st.setData(Qt.UserRole, r["asset_id"])
            self.t.setItem(i, 0, st)
            self.t.setItem(i, 1, QTableWidgetItem(r["name"]))
            self.t.setItem(i, 2, QTableWidgetItem(r["kind"]))
            self.t.setItem(i, 3, QTableWidgetItem(r["resolved"] or r["path"]))
            self.t.setItem(i, 4, QTableWidgetItem(", ".join(r["used_by"]) or "unused"))

    def _relink(self):
        row = self.t.currentRow()
        if row >= 0:
            self.host.relink_asset(self.t.item(row, 0).data(Qt.UserRole))
            self.fill()

    def _search(self):
        d = QFileDialog.getExistingDirectory(self, "Search folder")
        if d:
            n = self.host.search_relink(Path(d))
            self.host.statusBar().showMessage(f"Relinked {n} asset(s)", 5000)
            self.fill()


class ProceduralDialog(QDialog):
    LABELS = {"linear_array": "Repeat objects (linear array)", "circular_array": "Circular array",
              "facade": "Building façade", "turntable": "Product turntable", "terrain": "Terrain from height map (PNG)"}

    def __init__(self, parent, host):
        super().__init__(parent)
        self.host = host
        self.setWindowTitle("Procedural tools")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        note = QLabel("Parameterised, reproducible generators. Parameters and the random seed are stored in the "
                      "project; regenerating with the same values reproduces identical objects. No scripts are run.")
        note.setWordWrap(True)
        note.setObjectName("hint")
        lay.addWidget(note)
        self.tool = QComboBox()
        for k, v in self.LABELS.items():
            self.tool.addItem(v, k)
        lay.addWidget(self.tool)
        self.holder = QVBoxLayout()
        lay.addLayout(self.holder)
        f = form()
        self.seed = IntField(0, 2**31 - 1)
        f.addRow("Random seed", self.seed)
        lay.addLayout(f)
        self.values = {}
        self.form = None
        self.tool.currentIndexChanged.connect(self._build)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Generate")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._build()

    def _build(self):
        if self.form is not None:
            self.form.deleteLater()
        tool = self.tool.currentData()
        spec = procedural.TOOLS[tool]
        s = self.host.session
        self.values = {k: (list(p.default) if isinstance(p.default, list) else p.default) for k, p in spec.items()}
        if "source_id" in spec:
            self.values["source_id"] = s.selection.active
        if "target_id" in spec:
            self.values["target_id"] = s.selection.active
        if tool == "turntable":
            self.values["frame_start"] = s.doc.timeline["frame_start"]
            self.values["frame_end"] = s.doc.timeline["frame_end"]

        def refs():
            return [(o.id, o.name) for o in s.doc.objects.values()]
        show = {k: p for k, p in spec.items() if p.kind not in ("vec3", "str")}
        self.form = ParamForm(show, self._set, ref_choices=refs)
        self.form.set_values(self.values)
        self.holder.addWidget(self.form)
        self.path_row = None
        if tool == "terrain":
            row = QHBoxLayout()
            self.hm = QLineEdit()
            b = QPushButton("Browse…")
            b.clicked.connect(lambda: self.hm.setText(QFileDialog.getOpenFileName(self, "Height map", "", "PNG (*.png)")[0]))
            row.addWidget(QLabel("Height map"))
            row.addWidget(self.hm, 1)
            row.addWidget(b)
            w = QWidget()
            w.setLayout(row)
            self.holder.addWidget(w)
            self.path_row = w

    def _set(self, name, value):
        self.values[name] = value

    def params(self):
        v = dict(self.values)
        if self.tool.currentData() == "terrain":
            v["heightmap_path"] = self.hm.text().strip()
        return self.tool.currentData(), v, self.seed.value()


class VideoDialog(QDialog):
    def __init__(self, parent, job, default_bg):
        super().__init__(parent)
        self.setWindowTitle("Assemble MP4")
        self.setMinimumWidth(520)
        lay = QVBoxLayout(self)
        txt = (f"{len(job.frames)} validated PNG frames at {job.fps_num}/{job.fps_den} fps → H.264 MP4 (yuv420p, BT.709). "
               "The result is verified with ffprobe (size, frame count, frame rate, duration).")
        lab = QLabel(txt)
        lab.setWordWrap(True)
        lay.addWidget(lab)
        self.bg = ColorButton("Video background")
        self.bg.set_linear(default_bg or [0.02, 0.02, 0.022])
        self.use_bg = QCheckBox("Composite over this background colour")
        if job.transparent:
            warn = QLabel("These frames have a transparent background. MP4 cannot store alpha, so a background colour "
                          "is required.")
            warn.setWordWrap(True)
            warn.setStyleSheet(f"color: {C['warn']};")
            lay.addWidget(warn)
            self.use_bg.setChecked(True)
            self.use_bg.setEnabled(False)
        else:
            self.use_bg.setChecked(False)
            self.use_bg.setEnabled(False)
            self.bg.setEnabled(False)
        lay.addWidget(self.use_bg)
        lay.addWidget(self.bg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.button(QDialogButtonBox.Ok).setText("Assemble")
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.job = job

    def background_srgb(self):
        if not self.job.transparent:
            return None
        from ..core.imageio import linear_to_srgb
        return tuple(linear_to_srgb(min(1.0, c)) for c in self.bg.linear())
