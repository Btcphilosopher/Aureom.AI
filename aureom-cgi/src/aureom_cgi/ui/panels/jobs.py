"""Bottom panel tab: render jobs (progress, cancel, resume, video) and the
engine/application output log."""
from __future__ import annotations

import os
import subprocess
import sys
import time

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QTextCharFormat, QColor
from PySide6.QtWidgets import (QComboBox, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit, QProgressBar, QPushButton,
                               QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget)

from ...render.validate import summarize_ranges
from ..icons import icon
from ..theme import C

STATE_COLORS = {"completed": "ok", "failed": "error", "cancelled": "warn", "interrupted": "warn", "running": "cobalt_hi",
                "cancelling": "warn", "starting": "text_dim", "queued": "text_dim"}


class JobsPanel(QWidget):
    def __init__(self, host):
        super().__init__()
        self.host = host
        self.s = host.session
        lay = QVBoxLayout(self)
        lay.setContentsMargins(4, 2, 4, 4)
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["Render job", "State", "Progress", "Frames", "Output"])
        self.tree.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.tree.setRootIsDecorated(False)
        self.tree.itemSelectionChanged.connect(self._update_buttons)
        ll.addWidget(self.tree)
        row = QHBoxLayout()
        self.cancel_btn = QPushButton(icon("cancel"), "Cancel")
        self.cancel_btn.setObjectName("danger")
        self.cancel_btn.clicked.connect(lambda: self._job() and self.host.cancel_job(self._job()))
        self.resume_btn = QPushButton(icon("render_anim"), "Resume missing frames")
        self.resume_btn.clicked.connect(lambda: self._job() and self.host.act(self.s.render.resume, self._job()))
        self.video_btn = QPushButton(icon("video"), "Assemble MP4…")
        self.video_btn.clicked.connect(lambda: self._job() and self.host.assemble_video(self._job()))
        self.open_btn = QPushButton(icon("folder"), "Open folder")
        self.open_btn.clicked.connect(self._open)
        for b in (self.cancel_btn, self.resume_btn, self.video_btn, self.open_btn):
            row.addWidget(b)
        row.addStretch(1)
        ll.addLayout(row)
        self.detail = QLabel()
        self.detail.setObjectName("hint")
        self.detail.setWordWrap(True)
        ll.addWidget(self.detail)
        split.addWidget(left)
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        top = QHBoxLayout()
        top.addWidget(QLabel("Output"))
        self.level = QComboBox()
        self.level.addItems(["All messages", "Application & warnings", "Errors only"])
        top.addStretch(1)
        top.addWidget(self.level)
        clear = QPushButton("Clear")
        top.addWidget(clear)
        rl.addLayout(top)
        self.log = QPlainTextEdit()
        self.log.setReadOnly(True)
        self.log.setMaximumBlockCount(6000)
        self.log.setStyleSheet("font-family: monospace; font-size: 8.5pt;")
        clear.clicked.connect(self.log.clear)
        rl.addWidget(self.log)
        split.addWidget(right)
        split.setSizes([620, 520])
        lay.addWidget(split)
        self.items: dict[str, QTreeWidgetItem] = {}
        self.bars: dict[str, QProgressBar] = {}
        self._update_buttons()

    def _job(self):
        it = self.tree.currentItem()
        return self.s.render.jobs.get(it.data(0, Qt.UserRole)) if it else None

    def update_job(self, job):
        it = self.items.get(job.id)
        if it is None:
            it = QTreeWidgetItem(self.tree)
            it.setData(0, Qt.UserRole, job.id)
            it.setIcon(0, icon("render_still" if job.kind == "still" else "render_anim"))
            bar = QProgressBar()
            bar.setRange(0, 1000)
            self.tree.setItemWidget(it, 2, bar)
            self.items[job.id] = it
            self.bars[job.id] = bar
            self.tree.setCurrentItem(it)
        it.setText(0, f"{job.label} · rev {job.scene_revision} · {job.width}×{job.height} {job.format}")
        it.setText(1, job.state)
        it.setForeground(1, QColor(C[STATE_COLORS.get(job.state, "text")]))
        it.setText(3, f"{len(job.completed_frames)}/{len(job.frames)}")
        it.setText(4, os.path.basename(job.output_dir))
        frac = job.progress + (job.frame_progress / max(1, len(job.frames)) if job.state == "running" else 0)
        self.bars[job.id].setValue(int(min(1.0, frac) * 1000))
        self.bars[job.id].setFormat(f"{min(1.0, frac) * 100:.0f}%")
        if self._job() is job:
            self._update_buttons()

    def _update_buttons(self):
        job = self._job()
        running = job is not None and self.s.render.is_running(job)
        self.cancel_btn.setEnabled(running)
        self.resume_btn.setEnabled(job is not None and not running and bool(job.missing_frames))
        self.video_btn.setEnabled(job is not None and job.state == "completed" and job.kind == "animation"
                                  and job.format == "PNG")
        self.open_btn.setEnabled(job is not None)
        if job is None:
            self.detail.setText("Final renders run in separate worker processes from immutable scene snapshots.")
            return
        lines = [job.message]
        if job.validation:
            v = job.validation
            lines.append(f"Validated: {len(job.completed_frames)} ok, missing {summarize_ranges(v.get('missing', []))}"
                         + (f", {len(v.get('invalid', []))} invalid" if v.get("invalid") else ""))
        errs = [d for d in job.diagnostics if d.get("severity") in ("error", "warning")]
        for d in errs[:4]:
            lines.append(f"{d['severity']}: {d['message']}")
        self.detail.setText("\n".join(l for l in lines if l))

    def _open(self):
        job = self._job()
        if job:
            QDesktopServices.openUrl(QUrl.fromLocalFile(job.output_dir))

    def append_log(self, source: str, level: str, line: str):
        lvl = self.level.currentIndex()
        if lvl == 1 and level == "engine" and not any(w in line.lower() for w in ("error", "warning")):
            return
        if lvl == 2 and level not in ("error",) and "error" not in line.lower():
            return
        color = {"error": C["error"], "warning": C["warn"], "info": C["text_dim"], "app": C["text"]}.get(level, C["text_muted"])
        fmt = QTextCharFormat()
        fmt.setForeground(QColor(color))
        cur = self.log.textCursor()
        cur.movePosition(cur.MoveOperation.End)
        cur.insertText(f"{time.strftime('%H:%M:%S')} [{source}] {line}\n", fmt)
        self.log.setTextCursor(cur)
        self.log.ensureCursorVisible()
