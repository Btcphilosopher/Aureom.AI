"""Main window of AUREOM CGI — 3D Creation Studio."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from PySide6.QtCore import QByteArray, QSettings, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QGuiApplication, QKeySequence
from PySide6.QtWidgets import (QApplication, QDockWidget, QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow,
                               QMenuBar, QMessageBox, QPushButton, QScrollArea, QTabBar, QTabWidget, QVBoxLayout,
                               QWidget)

from .. import APP_TITLE, __version__
from ..app.session import AppSession
from ..core import procedural
from ..core.animation import playback_frame
from ..core.scene import SceneError
from ..engine.client import COMPLETED, STALE, EngineError
from ..project.assets import AssetError, prepare_relink, relink_candidate
from ..project.store import EXTENSION, ProjectError
from ..render.video import VideoError
from .bridge import Bridge
from .dialogs import (DiagnosticsDialog, EngineDialog, MissingAssetsDialog, ProceduralDialog, RecoveryDialog,
                      VideoDialog)
from .icons import icon
from .panels.create import CreatePanel
from .panels.jobs import JobsPanel
from .panels.outliner import OutlinerPanel
from .panels.preview import PreviewPanel
from .panels.properties import PropertiesPanel
from .panels.timeline import TimelinePanel
from .theme import C

WORKSPACES = ("Layout", "Model", "Materials", "Lighting", "Animate", "Render")
STATE_VERSION = 3


class MainWindow(QMainWindow):
    background_done = Signal(object, object, object)       # callback, result, exception

    def __init__(self, session: AppSession, use_gl: bool = True):
        super().__init__()
        self.session = session
        self.bridge = Bridge(session)
        self.playing = False
        self._play = None
        self._closing = False
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(icon("cube", C["copper"]))
        self.resize(1600, 960)
        self.setDockNestingEnabled(True)
        self.setCorner(Qt.BottomLeftCorner, Qt.LeftDockWidgetArea)
        self.setCorner(Qt.BottomRightCorner, Qt.RightDockWidgetArea)
        self._build_viewport(use_gl)
        self._build_central()
        self._build_docks()
        self._build_actions()
        self._build_topbar()
        self.statusBar().showMessage("Ready")
        self.sel_label = QLabel()
        self.sel_label.setObjectName("hint")
        self.statusBar().addPermanentWidget(self.sel_label)
        self._wire()
        self.default_state = self.saveState(STATE_VERSION)
        self.workspace_states: dict[str, QByteArray] = {}
        self._restore_settings()
        self.background_done.connect(lambda cb, res, exc: cb(res, exc))
        self.autosave_timer = QTimer(self)
        self.autosave_timer.timeout.connect(self._autosave_tick)
        self.autosave_timer.start(10_000)
        self.play_timer = QTimer(self)
        self.play_timer.setTimerType(Qt.PreciseTimer)
        self.play_timer.timeout.connect(self._play_tick)
        self.sync_timer = QTimer(self)
        self.sync_timer.setSingleShot(True)
        self.sync_timer.timeout.connect(self._request_geometry)
        self.refresh_timer = QTimer(self)
        self.refresh_timer.setSingleShot(True)
        self.refresh_timer.timeout.connect(self._refresh_panels)
        self.preview_timer = QTimer(self)
        self.preview_timer.setSingleShot(True)
        self.preview_timer.timeout.connect(self.render_preview)
        if self.session.engine_config is None:
            self._engine_label()                  # say so immediately instead of "starting…"
        self._full_refresh()

    # ================================================================ construction
    def _build_viewport(self, use_gl: bool):
        self.viewport = None
        if use_gl:
            try:
                from .viewport.gl_viewport import GLViewport
                self.viewport = GLViewport(self.session, self)
            except Exception as e:  # pragma: no cover - platform dependent
                self.session.log("ui", "warning", f"OpenGL viewport unavailable ({e}); using software viewport")
        if self.viewport is None:
            from .viewport.soft_viewport import SoftwareViewport
            self.viewport = SoftwareViewport(self.session, self)

    def _build_central(self):
        self.center = QTabWidget()
        self.center.setDocumentMode(True)
        self.center.addTab(self.viewport, icon("cube"), f"Viewport · interactive ({self.viewport.backend_name})")
        self.preview = PreviewPanel(self)
        self.center.addTab(self.preview, icon("preview"), "Rendered preview")
        self.setCentralWidget(self.center)

    def _dock(self, title, widget, area, name, scroll=False):
        d = QDockWidget(title, self)
        d.setObjectName(name)
        d.setFeatures(QDockWidget.DockWidgetMovable | QDockWidget.DockWidgetFloatable | QDockWidget.DockWidgetClosable)
        if scroll:
            sa = QScrollArea()
            sa.setWidgetResizable(True)
            sa.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
            sa.setWidget(widget)
            d.setWidget(sa)
        else:
            d.setWidget(widget)
        self.addDockWidget(area, d)
        return d

    def _build_docks(self):
        self.create_panel = CreatePanel(self)
        self.outliner = OutlinerPanel(self)
        self.props = PropertiesPanel(self)
        self.timeline = TimelinePanel(self)
        self.jobs = JobsPanel(self)
        self.d_create = self._dock("CREATE & MODEL", self.create_panel, Qt.LeftDockWidgetArea, "dock_create", scroll=True)
        self.d_outliner = self._dock("SCENE", self.outliner, Qt.RightDockWidgetArea, "dock_outliner")
        self.d_props = self._dock("PROPERTIES", self.props, Qt.RightDockWidgetArea, "dock_props")
        self.splitDockWidget(self.d_outliner, self.d_props, Qt.Vertical)
        self.d_timeline = self._dock("TIMELINE", self.timeline, Qt.BottomDockWidgetArea, "dock_timeline")
        self.d_jobs = self._dock("JOBS & OUTPUT", self.jobs, Qt.BottomDockWidgetArea, "dock_jobs")
        self.tabifyDockWidget(self.d_timeline, self.d_jobs)
        self.d_timeline.raise_()
        self.d_create.setMinimumWidth(282)
        self.d_outliner.setMinimumWidth(330)
        self.d_props.setMinimumWidth(330)
        self.d_timeline.setMinimumHeight(150)
        self._default_sizes()

    def _default_sizes(self):
        self.resizeDocks([self.d_create], [292], Qt.Horizontal)
        self.resizeDocks([self.d_outliner, self.d_props], [440, 440], Qt.Horizontal)
        self.resizeDocks([self.d_outliner, self.d_props], [250, 600], Qt.Vertical)
        self.resizeDocks([self.d_timeline], [220], Qt.Vertical)

    def showEvent(self, ev):
        super().showEvent(ev)
        if not getattr(self, "_shown_once", False):
            self._shown_once = True
            if self.current_workspace not in self.workspace_states:
                # dock sizes only apply once the window has a real geometry
                QTimer.singleShot(0, self._first_layout)

    def _first_layout(self):
        self._default_sizes()
        self.default_state = self.saveState(STATE_VERSION)

    def _act(self, menu, text, cb, shortcut=None, ic=None, tip=None, checkable=False):
        a = QAction(icon(ic), text, self) if ic else QAction(text, self)
        if shortcut:
            a.setShortcut(QKeySequence(shortcut))
            a.setShortcutContext(Qt.WindowShortcut)
        if tip:
            a.setStatusTip(tip)
            a.setToolTip(tip)
        a.setCheckable(checkable)
        a.triggered.connect(lambda checked=False: cb())
        if menu is not None:
            menu.addAction(a)
        self.addAction(a)
        return a

    def _build_actions(self):
        mb = QMenuBar()
        self.menu_bar = mb
        m = mb.addMenu("&File")
        self._act(m, "New project", self.new_project, "Ctrl+N", "cube")
        self._act(m, "Open project…", self.open_project, "Ctrl+O", "folder")
        self.a_save = self._act(m, "Save", self.save, "Ctrl+S", "save")
        self._act(m, "Save as…", self.save_as, "Ctrl+Shift+S", "save")
        m.addSeparator()
        self._act(m, "Import model (glTF/GLB/OBJ)…", self.import_model, "Ctrl+I", "import")
        self._act(m, "Export selection or scene…", self.export_scene, "Ctrl+E", "export")
        self._act(m, "Write engine snapshot (.blend)", self.write_snapshot, None, "engine",
                  "Optional engine-native snapshot of the scene; derived, regenerated on demand")
        m.addSeparator()
        self._act(m, "Assets and missing files…", lambda: MissingAssetsDialog(self, self).exec(), None, "texture")
        self._act(m, "Recover autosaved work…", self.check_recovery, None, "reset")
        self._act(m, "Engine settings…", self.engine_dialog, None, "engine")
        m.addSeparator()
        self._act(m, "Quit", self.close, "Ctrl+Q")
        m = mb.addMenu("&Edit")
        self.a_undo = self._act(m, "Undo", self.undo, "Ctrl+Z", "undo")
        self.a_redo = self._act(m, "Redo", self.redo, "Ctrl+Shift+Z", "redo")
        self._act(None, "Redo (alt)", self.redo, "Ctrl+Y")
        m.addSeparator()
        self.a_dup = self._act(m, "Duplicate", self.duplicate, "Shift+D", "duplicate")
        self.a_del = self._act(m, "Delete", self.delete_selected, "Delete", "delete")
        self.a_rename = self._act(m, "Rename…", self.rename_active, "F2")
        m.addSeparator()
        self._act(m, "Select all", lambda: self.session.selection.set(list(self.session.doc.objects)), "Ctrl+A")
        self._act(m, "Select none", lambda: self.session.selection.set([]), "Alt+A")
        m = mb.addMenu("&Add")
        for p in ("cube", "plane", "sphere", "cylinder", "cone", "torus"):
            self._act(m, p.title(), lambda p=p: self.add_primitive(p), None, p)
        m.addSeparator()
        for k in ("point", "spot", "area", "sun"):
            self._act(m, f"{k.title()} light", lambda k=k: self.add_light(k), None, f"light_{k}")
        self._act(m, "Three-point lighting", self.three_point, None, "light_area")
        m.addSeparator()
        self._act(m, "Camera (from current view)", self.add_camera, None, "camera")
        self._act(m, "Empty", self.add_empty, None, "empty")
        self._act(m, "Collection", lambda: self.act(self.session.editor.add_collection, "Collection"), None, "collection")
        m = mb.addMenu("&Object")
        self.a_parent = self._act(m, "Parent to active", self.parent_to_active, "Ctrl+P")
        self.a_unparent = self._act(m, "Clear parent (keep transform)", self.clear_parent, "Alt+P")
        m.addSeparator()
        self._act(m, "Move (G)", lambda: self.viewport.start_modal("move"))
        self._act(m, "Rotate (R)", lambda: self.viewport.start_modal("rotate"))
        self._act(m, "Scale (S)", lambda: self.viewport.start_modal("scale"))
        self.a_reset = self._act(m, "Reset transform", lambda: self.act(self.session.editor.reset_transform,
                                                                        self.session.selection.ids), "Alt+R")
        m.addSeparator()
        self._act(m, "Hide selected", lambda: self.act(self.session.editor.set_flag, self.session.selection.ids, "visible", False), "H")
        self._act(m, "Show all", lambda: self.act(self.session.editor.set_flag,
                                                   [o.id for o in self.session.doc.objects.values() if not o.visible],
                                                   "visible", True), "Alt+H")
        self._act(m, "Toggle lock", self.toggle_lock, "Ctrl+L", "lock")
        m.addSeparator()
        for t in ("bevel", "subdivision", "solidify", "boolean"):
            self._act(m, f"Add {t} modifier", lambda t=t: self.add_modifier(t), None, t)
        self._act(m, "Procedural tools…", self.procedural_dialog, None, "procedural")
        m = mb.addMenu("&View")
        for i, ws in enumerate(WORKSPACES):
            self._act(m, f"{ws} workspace", lambda ws=ws: self.set_workspace(ws), f"Ctrl+{i + 1}")
        self._act(m, "Reset workspace layout", self.reset_workspace, "Ctrl+Shift+R", "reset")
        m.addSeparator()
        self._act(m, "Frame selected", self.viewport.frame_selected, None, "frame")
        self._act(m, "Frame all", lambda: self.viewport.frame_selected(True))
        self._act(m, "Look through render camera", self.viewport.toggle_camera_view, None, "camera")
        for name, key in (("front", None), ("right", None), ("top", None)):
            self._act(m, f"{name.title()} view", lambda n=name: (setattr(self.viewport, "camera_view", False),
                                                                 self.viewport.cam.set_named(n), self.viewport.update()))
        self._act(m, "Toggle orthographic navigation", lambda: (setattr(self.viewport.cam, "ortho", not self.viewport.cam.ortho),
                                                                 self.viewport.update()))
        m.addSeparator()
        for d in (self.d_create, self.d_outliner, self.d_props, self.d_timeline, self.d_jobs):
            m.addAction(d.toggleViewAction())
        m = mb.addMenu("A&nimation")
        self._act(m, "Play / pause", self.toggle_play, "Space", "play")
        self._act(m, "Next frame", lambda: self.step_frame(1), "Right", "step_fwd")
        self._act(m, "Previous frame", lambda: self.step_frame(-1), "Left", "step_back")
        self._act(m, "Next keyframe", lambda: self.jump_key(1), "Up", "key_next")
        self._act(m, "Previous keyframe", lambda: self.jump_key(-1), "Down", "key_prev")
        self._act(m, "Jump to start", lambda: self.set_frame(self.session.doc.timeline["frame_start"]), "Shift+Left", "jump_start")
        self._act(m, "Jump to end", lambda: self.set_frame(self.session.doc.timeline["frame_end"]), "Shift+Right", "jump_end")
        m.addSeparator()
        self._act(m, "Insert transform keyframes", self.insert_keys, "I", "keyframe_add")
        self._act(m, "Delete selected keyframes", lambda: self.timeline.keys.delete_selected(), None, "delete")
        self._act(m, "Copy keyframes", lambda: self.timeline.keys.copy())
        self._act(m, "Paste keyframes at current frame", lambda: self.timeline.keys.paste())
        m = mb.addMenu("&Render")
        self.a_preview = self._act(m, "Render preview (fast)", self.render_preview, "F9", "preview")
        self.a_still = self._act(m, "Render still (final)", self.render_still, "F12", "render_still")
        self.a_anim = self._act(m, "Render animation (final)", self.render_animation, "Ctrl+F12", "render_anim")
        self.a_cancel = self._act(m, "Cancel running render", self.cancel_running, "Ctrl+.", "cancel")
        m.addSeparator()
        self._act(m, "Probe EEVEE availability", self.probe_eevee, None, "engine",
                  "Test EEVEE in a disposable worker (it can abort processes without a GPU/EGL)")
        m = mb.addMenu("&Help")
        self._act(m, "About AUREOM CGI", self.about)
        self._act(m, "Keyboard shortcuts", self.shortcuts_help)

    def _build_topbar(self):
        holder = QWidget()
        v = QVBoxLayout(holder)
        v.setContentsMargins(0, 0, 0, 0)
        v.setSpacing(0)
        v.addWidget(self.menu_bar)
        bar = QFrame()
        bar.setObjectName("topbar")
        h = QHBoxLayout(bar)
        h.setContentsMargins(10, 3, 10, 3)
        brand = QLabel(f"<span style='color:{C['copper']};font-weight:800;letter-spacing:2px'>AUREOM</span>"
                       f"<span style='color:{C['text']};font-weight:600;letter-spacing:1px'> CGI</span>")
        h.addWidget(brand)
        h.addSpacing(18)
        self.ws_tabs = QTabBar()
        self.ws_tabs.setObjectName("workspaces")
        self.ws_tabs.setDrawBase(False)
        self.ws_tabs.setExpanding(False)
        self.ws_tabs.setUsesScrollButtons(False)
        for ws in WORKSPACES:
            self.ws_tabs.addTab(ws)
        self.ws_tabs.currentChanged.connect(lambda i: self.set_workspace(WORKSPACES[i], from_tab=True))
        h.addWidget(self.ws_tabs)
        h.addStretch(1)
        self.save_label = QLabel()
        h.addWidget(self.save_label)
        h.addSpacing(14)
        self.engine_btn = QPushButton(icon("engine"), "Engine: starting…")
        self.engine_btn.setFlat(True)
        self.engine_btn.clicked.connect(self.engine_dialog)
        h.addWidget(self.engine_btn)
        h.addSpacing(14)
        for a, text, name in ((self.a_preview, "Preview", ""), (self.a_still, "Still", "accent"),
                              (self.a_anim, "Animation", ""), (self.a_cancel, "Cancel", "danger")):
            b = QPushButton(a.icon(), text)
            if name:
                b.setObjectName(name)
            b.setToolTip(f"{a.text()} ({a.shortcut().toString()})")
            b.clicked.connect(a.trigger)
            a.changed.connect(lambda a=a, b=b: b.setEnabled(a.isEnabled()))
            h.addWidget(b)
        v.addWidget(bar)
        self.setMenuWidget(holder)

    def _wire(self):
        b = self.bridge
        b.document_changed.connect(self._doc_changed)
        b.document_replaced.connect(self._full_refresh)
        b.history_changed.connect(self._history_changed)
        b.selection_changed.connect(self._selection_changed)
        b.status.connect(self._status_event)
        b.job_updated.connect(self._job_updated)
        b.geometry_updated.connect(lambda ids: (self.viewport.update(), self.refresh_timer.start(30)))
        b.preview_finished.connect(self._preview_finished)
        b.log.connect(self.jobs.append_log)

    # ================================================================ settings / workspaces
    def _restore_settings(self):
        st = self._settings()
        geo = st.value("geometry")
        if geo is not None:
            self.restoreGeometry(geo)
        for ws in WORKSPACES:
            v = st.value(f"workspace/{ws}")
            if v is not None:
                self.workspace_states[ws] = v
        self.current_workspace = st.value("workspace/current", "Layout")
        if self.current_workspace not in WORKSPACES:
            self.current_workspace = "Layout"
        self.ws_tabs.blockSignals(True)
        self.ws_tabs.setCurrentIndex(WORKSPACES.index(self.current_workspace))
        self.ws_tabs.blockSignals(False)
        self._apply_workspace(self.current_workspace, restore=True)

    def _save_settings(self):
        st = self._settings()
        st.setValue("geometry", self.saveGeometry())
        self.workspace_states[self.current_workspace] = self.saveState(STATE_VERSION)
        for ws, state in self.workspace_states.items():
            st.setValue(f"workspace/{ws}", state)
        st.setValue("workspace/current", self.current_workspace)

    @staticmethod
    def _settings() -> QSettings:
        """Window/workspace layout lives next to the other user data (honours
        AUREOM_DATA_DIR), not in the platform registry."""
        from ..engine.config import user_data_dir
        return QSettings(str(user_data_dir() / "ui-layout.ini"), QSettings.IniFormat)

    def set_workspace(self, ws: str, from_tab: bool = False):
        if ws == getattr(self, "current_workspace", None) and from_tab:
            return
        self.workspace_states[self.current_workspace] = self.saveState(STATE_VERSION)
        self.current_workspace = ws
        if not from_tab:
            self.ws_tabs.blockSignals(True)
            self.ws_tabs.setCurrentIndex(WORKSPACES.index(ws))
            self.ws_tabs.blockSignals(False)
        self._apply_workspace(ws, restore=True)

    def _apply_workspace(self, ws: str, restore: bool):
        state = self.workspace_states.get(ws)
        if restore and state is not None and self.restoreState(state, STATE_VERSION):
            pass
        else:
            self.restoreState(self.default_state, STATE_VERSION)
            for d in (self.d_create, self.d_outliner, self.d_props, self.d_timeline, self.d_jobs):
                d.show()
            if getattr(self, "_shown_once", False):
                self._default_sizes()
            if ws == "Model":
                self.d_jobs.hide()
            elif ws == "Animate":
                self.resizeDocks([self.d_timeline], [340], Qt.Vertical)
            elif ws == "Render":
                self.d_create.hide()
                self.d_jobs.raise_()
                self.resizeDocks([self.d_jobs], [300], Qt.Vertical)
        page = {"Layout": "Object", "Model": "Modifiers", "Materials": "Material", "Lighting": "Light",
                "Animate": "Object", "Render": "Render"}[ws]
        self.props.show_page(page)
        self.center.setCurrentIndex(1 if ws in ("Render",) else 0)
        if ws == "Animate":
            self.d_timeline.raise_()
        self.statusBar().showMessage(f"{ws} workspace", 2000)

    def reset_workspace(self):
        self.workspace_states.pop(self.current_workspace, None)
        self._apply_workspace(self.current_workspace, restore=False)
        self.statusBar().showMessage(f"{self.current_workspace} workspace reset to its default layout", 4000)

    # ================================================================ helpers
    def act(self, fn, *args, **kwargs):
        """Run an editing operation; report failures instead of raising.
        Returns the result (True for None) or False on failure."""
        try:
            r = fn(*args, **kwargs)
            return True if r is None else r
        except (SceneError, EngineError, ProjectError, AssetError, VideoError, ValueError, RuntimeError, KeyError) as e:
            msg = str(e).strip("'\"")
            self.statusBar().showMessage(f"⚠ {msg}", 8000)
            self.session.log("app", "warning", msg)
            return False

    def background(self, label: str, work, done):
        """Run blocking engine work off the GUI thread; ``done(result, exc)``
        runs back on the GUI thread."""
        self.statusBar().showMessage(f"{label}…")

        def run():
            try:
                res, exc = work(), None
            except Exception as e:  # reported on the GUI thread
                res, exc = None, e
            self.background_done.emit(done, res, exc)
        threading.Thread(target=run, daemon=True, name=f"aureom-{label}").start()

    def viewport_status(self, text: str):
        if text:
            self.statusBar().showMessage(text)
        else:
            self.statusBar().clearMessage()

    def after_edit(self):
        self.refresh_timer.start(0)

    def snap_enabled(self):
        return self.create_panel.snap.isChecked()

    def snap_step(self):
        return self.create_panel.snap_step.value()

    def rotation_snap(self):
        return self.create_panel.rot_snap.value()

    def pivot_mode(self):
        return self.create_panel.pivot.currentData()

    # ================================================================ reactions
    def _doc_changed(self, cs):
        self.viewport.update()
        self.timeline.keys.update()
        self.refresh_timer.start(40)
        self.sync_timer.start(120)
        if self.preview.auto.isChecked():
            self.preview_timer.start(800)
        self.preview.refresh_status()

    def _refresh_panels(self):
        self.outliner.rebuild()
        self.props.refresh()
        self.create_panel.refresh()
        self.timeline.refresh()
        self._update_actions()

    def _full_refresh(self):
        self.viewport.update()
        self.timeline.keys.fit()
        self._refresh_panels()
        self._history_changed()
        self._request_geometry()

    def _selection_changed(self):
        self.outliner.sync_selection()
        if self.current_workspace == "Layout":
            a = self.session.selection.active
            self.props.auto_page_for(self.session.doc.objects.get(a) if a else None)
        self.props.refresh()
        self.create_panel.refresh()
        self.timeline.keys.update()
        self.viewport.update()
        self._update_actions()
        n = len(self.session.selection.ids)
        a = self.session.selection.active
        self.sel_label.setText(f"{n} selected" + (f" · active: {self.session.doc.objects[a].name}" if a in self.session.doc.objects else ""))

    def _history_changed(self):
        h = self.session.history
        self.a_undo.setEnabled(h.can_undo())
        self.a_redo.setEnabled(h.can_redo())
        self.a_undo.setText(f"Undo {h.undo_label()}" if h.can_undo() else "Undo")
        self.a_redo.setText(f"Redo {h.redo_label()}" if h.can_redo() else "Redo")
        self._update_save_label()

    def _update_save_label(self, extra: str = ""):
        s = self.session
        name = s.path.name if s.path else "Untitled"
        short = name if len(name) <= 28 else name[:26] + "…"
        if s.dirty:
            txt = f"<span style='color:{C['copper']}'>●</span> {short} · unsaved · rev {s.doc.revision}"
        else:
            txt = f"<span style='color:{C['ok']}'>●</span> {short} · saved · rev {s.doc.revision}"
        if s.autosaver.count and s.dirty:
            txt += f" · autosaved {time.strftime('%H:%M', time.localtime())}" if extra == "autosaved" else ""
        self.save_label.setText(txt)
        self.setWindowTitle(f"{'• ' if s.dirty else ''}{name} — {APP_TITLE}")

    def _update_actions(self):
        s = self.session
        has = bool(s.selection.ids)
        self.a_dup.setEnabled(has)
        self.a_del.setEnabled(has)
        self.a_rename.setEnabled(s.selection.active is not None)
        self.a_parent.setEnabled(len(s.selection.ids) > 1)
        self.a_unparent.setEnabled(any(s.doc.objects[i].parent_id for i in s.selection.ids if i in s.doc.objects))
        self.a_reset.setEnabled(has)
        running = any(s.render.is_running(j) for j in s.render.jobs.values())
        self.a_cancel.setEnabled(running)
        cam = s.doc.active_camera_id is not None
        self.a_still.setEnabled(cam)
        self.a_anim.setEnabled(cam)
        self.a_preview.setEnabled(cam)

    def _status_event(self, status: str, info):
        info = info or {}
        if status.startswith("engine_"):
            st = status[7:]
            role = info.get("role", "")
            if st == "ready" and role == "scene":
                self._engine_label()
                self._request_geometry()
            elif st == "crashed":
                self.engine_btn.setText(f"Engine: {role} worker crashed — restarting")
                self.engine_btn.setStyleSheet(f"color: {C['warn']};")
                self.session.log("app", "error", f"{role} engine worker exited (code {info.get('code')}); restarting")
            elif st == "restarted":
                self._engine_label()
                self.session.log("app", "info", f"{role} engine worker restarted (pid {info.get('pid')})")
                self.session.sync.clear()
                self._request_geometry()
            elif st == "gave_up":
                self.engine_btn.setText("Engine: stopped after repeated crashes")
                self.engine_btn.setStyleSheet(f"color: {C['error']};")
        elif status == "saved":
            self._update_save_label()
        elif status == "autosaved":
            self._update_save_label("autosaved")
            self.statusBar().showMessage(f"Autosaved revision {info.get('revision')}", 3000)

    def _engine_label(self):
        e = self.session.engine
        if e and e.info:
            self.engine_btn.setText(f"Blender {e.info['blender_version_string']}  ●")
            self.engine_btn.setStyleSheet(f"color: {C['ok']};")
            self.engine_btn.setToolTip(f"{e.config.describe()}\nscene worker pid {e.scene.pid}, preview worker pid "
                                       f"{e.preview.pid}\nrestarts: {e.scene.restarts + e.preview.restarts}, stale results "
                                       f"rejected: {e.scene.stale_rejections + e.preview.stale_rejections}")
        elif self.session.engine_config is None:
            self.engine_btn.setText("Engine: not configured — click to set up")
            self.engine_btn.setStyleSheet(f"color: {C['warn']};")
        else:
            self.engine_btn.setText(f"Engine: unavailable — {self.session.engine_error or 'see log'}")
            self.engine_btn.setStyleSheet(f"color: {C['error']};")

    def start_engine(self):
        if self.session.engine_config is None:
            self._engine_label()
            return

        def done(res, exc):
            if exc is not None:
                self.session.engine_error = str(exc)
                self.session.log("app", "error", f"engine start failed: {exc}")
            self._engine_label()
            self._request_geometry()
            self.props.refresh()
        self.background("Starting engine", self.session.ensure_engine, done)

    def _request_geometry(self):
        if self.session.engine is not None:
            try:
                self.session.sync.request(self.session.current_frame)
            except Exception as e:
                self.session.log("app", "warning", f"geometry request failed: {e}")

    def _job_updated(self, job):
        self.jobs.update_job(job)
        self._update_actions()
        if job.state == "completed" and job.kind == "still":
            p = job.frame_file(job.frames[0])
            self.preview.show_result({"path": str(p), "engine": f"final {job.engine}", "samples": job.samples,
                                      "width": job.width, "height": job.height, "frame": job.frames[0], "seconds": 0.0,
                                      "revision": job.scene_revision, "diagnostics": job.diagnostics})
            self.preview.title.setText(f"Final still render — {p.name}")
            self.statusBar().showMessage(f"Still rendered and validated: {p}", 8000)
        elif job.state in ("completed", "failed", "cancelled"):
            self.statusBar().showMessage(job.summary(), 8000)

    def _preview_finished(self, h):
        if h.state == COMPLETED:
            self.preview.title.setText("Rendered preview — not interactive (engine output image)")
            self.preview.show_result({**h.result, "revision": h.request.scene_revision})
            self.statusBar().showMessage(f"Preview rendered in {h.result['seconds']:.2f} s", 4000)
        elif h.state == STALE:
            self.preview.show_busy(f"Discarded a stale preview (revision {h.request.scene_revision}); the scene "
                                   f"changed while it rendered.")
            if self.preview.auto.isChecked():
                self.preview_timer.start(100)
        else:
            err = h.error or {}
            self.preview.show_busy(f"<span style='color:{C['error']}'>Preview failed: {err.get('message', h.state)}</span>")

    # ================================================================ frame / playback
    def set_frame(self, f: int):
        f = max(0, int(f))
        if f == self.session.current_frame:
            return
        self.session.current_frame = f
        self.viewport.update()
        self.timeline.refresh()
        self.refresh_timer.start(60)
        if any(m.type == "boolean" for o in self.session.doc.objects.values() if o.mesh for m in o.mesh.modifiers):
            self.sync_timer.start(60)

    def step_frame(self, d: int):
        self.set_frame(self.session.current_frame + d)

    def jump_key(self, direction: int):
        frames = sorted({k["frame"] for _, t in self.timeline.keys.rows() for k in t.keys})
        cur = self.session.current_frame
        cand = [f for f in frames if (f > cur if direction > 0 else f < cur)]
        if cand:
            self.set_frame(cand[0] if direction > 0 else cand[-1])

    def toggle_play(self):
        if self.playing:
            self.playing = False
            self.play_timer.stop()
        else:
            tl = self.session.doc.timeline
            if self.session.current_frame >= tl["frame_end"] or self.session.current_frame < tl["frame_start"]:
                self.session.current_frame = tl["frame_start"]
            self.playing = True
            self._play = {"t0": time.perf_counter(), "f0": self.session.current_frame, "last": self.session.current_frame,
                          "dropped": 0, "shown": 0}
            self.play_timer.start(5)
        self.timeline.refresh()

    def _play_tick(self):
        tl = self.session.doc.timeline
        st = self._play
        elapsed = time.perf_counter() - st["t0"]
        offset_s = (st["f0"] - tl["frame_start"]) * tl["fps_den"] / tl["fps_num"]
        f, finished = playback_frame(elapsed + offset_s, tl["frame_start"], tl["frame_end"], tl["fps_num"], tl["fps_den"],
                                     tl["loop"])
        if f != st["last"]:
            step = f - st["last"]
            if step > 1:
                st["dropped"] += step - 1
            st["last"] = f
            st["shown"] += 1
            self.session.current_frame = f
            self.viewport.repaint()
            self.timeline.refresh()
            target = tl["fps_num"] / tl["fps_den"]
            self.timeline.set_perf(f"target {target:.3f} fps · viewport {self.viewport.measured_fps:.0f} fps drawn · "
                                   f"{st['dropped']} frame(s) skipped to keep time")
        if finished:
            self.toggle_play()
            self.refresh_timer.start(0)

    def insert_keys(self):
        ids = [i for i in self.session.selection.ids if i in self.session.doc.objects]
        if not ids:
            self.statusBar().showMessage("Select objects to key", 3000)
            return
        interp = self.timeline.new_key_interpolation()
        h = self.session.history
        h.begin_gesture(f"Insert keyframes @ {self.session.current_frame}")
        try:
            for oid in ids:
                over = self.session.doc.animated_values(self.session.current_frame) if self.session.doc.tracks else {}
                o = self.session.doc.objects[oid]
                for prop in ("location", "rotation", "scale"):
                    val = over.get((oid, f"transform.{prop}"), getattr(o.transform, prop))
                    self.act(self.session.editor.insert_keyframe, oid, f"transform.{prop}", self.session.current_frame,
                             list(val), interp)
        finally:
            h.end_gesture()
        self.statusBar().showMessage(f"Keyed location/rotation/scale of {len(ids)} object(s) at frame "
                                     f"{self.session.current_frame} ({interp})", 4000)

    # ================================================================ object commands
    def _select(self, oid):
        if oid and oid is not True:
            self.session.selection.set([oid], oid)

    def add_primitive(self, p):
        self._select(self.act(self.session.editor.add_primitive, p))

    def _focus_point(self):
        ids = [i for i in self.session.selection.ids if i in self.session.doc.objects]
        if ids:
            pts = [self.session.editor.world_location(i) for i in ids]
            return [sum(p[k] for p in pts) / len(pts) for k in range(3)]
        return [0.0, 0.0, 0.0]

    def add_light(self, kind):
        target = self._focus_point()
        loc = [target[0] + 2.0, target[1] - 2.0, target[2] + 3.0]
        defaults = {"point": {"power": 200.0}, "spot": {"power": 500.0}, "area": {"power": 150.0}, "sun": {"strength": 3.0}}
        h = self.session.history
        h.begin_gesture(f"Add {kind} light")
        try:
            oid = self.act(self.session.editor.add_light, kind, location=loc, **defaults[kind])
            if oid and kind != "point":
                self.act(self.session.editor.look_at, oid, None, target)
        finally:
            h.end_gesture()
        self._select(oid)

    def add_camera(self):
        vc = self.viewport.cam
        make_active = self.session.doc.active_camera_id is None
        oid = self.act(self.session.editor.add_camera, "Camera", list(vc.eye()), list(vc.euler()), make_active)
        self._select(oid)
        if oid and not make_active:
            self.statusBar().showMessage("Camera added from the current view. Use Properties ▸ Camera ▸ “Set as render "
                                         "camera” to render through it.", 6000)

    def add_empty(self):
        self._select(self.act(self.session.editor.add_empty, "Empty", self._focus_point()))

    def add_modifier(self, t):
        s = self.session
        a = s.selection.active
        if not a or a not in s.doc.objects or s.doc.objects[a].type != "mesh":
            self.statusBar().showMessage("Select a mesh object first", 4000)
            return
        params = {}
        if t == "boolean":
            others = [i for i in s.selection.ids if i != a and s.doc.objects[i].type == "mesh"]
            if others:
                params["operand_id"] = others[0]
            else:
                self.statusBar().showMessage("Boolean added without an operand: choose one in Properties ▸ Modifiers "
                                             "(or select the operand together with the target).", 7000)
        if self.act(s.editor.add_modifier, a, t, **params):
            self.props.show_page("Modifiers")

    def duplicate(self):
        ids = list(self.session.selection.ids)
        if not ids:
            return
        mapping = self.act(self.session.editor.duplicate_objects, ids)
        if mapping and mapping is not True:
            new = [mapping[i] for i in ids]
            self.session.selection.set(new, mapping.get(self.session.selection.active, new[-1]))
            self.viewport.setFocus()
            self.viewport.start_modal("move")

    def delete_selected(self):
        ids = list(self.session.selection.ids)
        if ids:
            self.act(self.session.editor.delete_objects, ids)

    def rename_active(self):
        from PySide6.QtWidgets import QInputDialog
        a = self.session.selection.active
        if a in self.session.doc.objects:
            name, ok = QInputDialog.getText(self, "Rename", "Name:", text=self.session.doc.objects[a].name)
            if ok:
                self.act(self.session.editor.rename, "objects", a, name)

    def parent_to_active(self):
        s = self.session
        a = s.selection.active
        kids = [i for i in s.selection.ids if i != a]
        if a and kids:
            self.act(s.editor.set_parent, kids, a, True)

    def clear_parent(self):
        ids = [i for i in self.session.selection.ids if self.session.doc.objects[i].parent_id]
        if ids:
            self.act(self.session.editor.set_parent, ids, None, True)

    def toggle_lock(self):
        s = self.session
        ids = list(s.selection.ids)
        if ids:
            self.act(s.editor.set_flag, ids, "locked", not s.doc.objects[ids[0]].locked)

    def three_point(self):
        import numpy as np
        ids = [i for i in self.session.selection.ids if i in self.session.doc.objects]
        center, size = self._focus_point(), 1.0
        pts = []
        for it in self.viewport.items:
            if (not ids or it.oid in ids) and it.kind == "mesh" and it.mesh is not None and len(it.mesh.positions):
                pts.append(it.mesh.positions.astype(float) @ it.world[:3, :3].T + it.world[:3, 3])
        if pts:
            allp = np.vstack(pts)
            center = list((allp.min(0) + allp.max(0)) / 2)
            size = float(np.linalg.norm(allp.max(0) - allp.min(0)))
        r = self.act(self.session.editor.add_three_point_lighting, None, center, size)
        if r and r is not True:
            self.session.selection.set(r, r[0])
            self.statusBar().showMessage("Added key (area), fill (area) and rim (spot) lights — real scene lights you can edit", 5000)

    def apply_modifier(self, oid, mid):
        def done(res, exc):
            if exc is not None:
                self.statusBar().showMessage(f"⚠ Apply failed, nothing changed: {exc}", 9000)
                return
            if self.act(self.session.commit_modifier_application, oid, mid, res):
                self.statusBar().showMessage(f"Modifier applied: {res['vertex_count']} vertices, {res['face_count']} faces", 5000)
        self.background("Applying modifier in the engine", lambda: self.session.evaluate_modifier_application(oid, mid), done)

    def procedural_dialog(self):
        dlg = ProceduralDialog(self, self)
        if dlg.exec():
            tool, params, seed = dlg.params()
            gid = self.act(procedural.run_tool, self.session.editor, tool, params, seed)
            if gid and gid is not True:
                ids = [i for i in self.session.doc.generators[gid].object_ids if i in self.session.doc.objects]
                if ids:
                    self.session.selection.set(ids, ids[0])
                self.statusBar().showMessage(f"Generated with seed {seed}; parameters stored in the project", 5000)

    # ================================================================ assets / import / export
    def relink_asset(self, aid):
        a = self.session.doc.assets.get(aid)
        if a is None:
            return
        flt = "Images (*.png *.jpg *.jpeg *.hdr *.exr)"
        path, _ = QFileDialog.getOpenFileName(self, f"Relink {a.name}", "", flt)
        if path:
            fields = self.act(prepare_relink, a, Path(path), self.session.project_root)
            if fields and fields is not True:
                self.act(self.session.editor.relink_asset, aid, fields["path"], fields["sha256"], fields["size_bytes"],
                         fields["info"])

    def search_relink(self, folder: Path) -> int:
        n = 0
        for r in self.session.missing_assets():
            a = self.session.doc.assets[r["asset_id"]]
            cand = relink_candidate(a, folder)
            if cand:
                fields = self.act(prepare_relink, a, cand, self.session.project_root)
                if fields and fields is not True and self.act(self.session.editor.relink_asset, a.id, fields["path"],
                                                              fields["sha256"], fields["size_bytes"], fields["info"]):
                    n += 1
        return n

    def import_model(self):
        path, _ = QFileDialog.getOpenFileName(self, "Import model", "", "3D models (*.glb *.gltf *.obj)")
        if not path:
            return

        def done(prepared, exc):
            if exc is not None:
                DiagnosticsDialog(self, "Import failed", f"Import failed: {exc}", [], ok=False).exec()
                return
            report = prepared[0]
            if report.ok:
                report = self.act(self.session.commit_import, prepared)
                if report is False:
                    return
                self.session.selection.set(report.object_ids, report.object_ids[0] if report.object_ids else None)
                self.viewport.frame_selected()
            u = report.units or {}
            extra = [f"Units: {u.get('declared', '—')}", f"Orientation: {u.get('orientation', '—')}",
                     f"Size: {', '.join(f'{v:.3f}' for v in u.get('size', []))} m" if u.get("size") else ""]
            title = f"Imported {Path(report.path).name}: {len(report.object_ids)} object(s)" if report.ok else \
                f"Import of {Path(report.path).name} failed: {report.error}"
            DiagnosticsDialog(self, "Import report", title, report.diagnostics, [e for e in extra if e], ok=report.ok).exec()
        self.background("Importing", lambda: self.session.prepare_import(Path(path)), done)

    def export_scene(self):
        path, flt = QFileDialog.getSaveFileName(self, "Export", "", "glTF binary (*.glb);;glTF separate (*.gltf);;OBJ (*.obj)")
        if not path:
            return
        fmt = Path(path).suffix.lower().lstrip(".")
        if fmt not in ("glb", "gltf", "obj"):
            fmt = "glb"
            path += ".glb"
        ids = list(self.session.selection.ids) or None

        def done(res, exc):
            if exc is not None:
                DiagnosticsDialog(self, "Export failed", str(exc), [], ok=False).exec()
                return
            DiagnosticsDialog(self, "Export", f"Exported {res['objects']} object(s) to {Path(res['path']).name} "
                              f"({res['size_bytes'] / 1024:.0f} KiB)", res.get("diagnostics", []),
                              ["What is not preserved:"] + res["notes"]).exec()
        self.background("Exporting", lambda: self.session.export(Path(path), fmt, ids), done)

    def write_snapshot(self):
        def done(res, exc):
            if exc is not None:
                self.statusBar().showMessage(f"⚠ Snapshot failed: {exc}", 8000)
            else:
                self.statusBar().showMessage(f"Engine snapshot written: {res['path']} ({res['size_bytes'] / 1024:.0f} KiB)", 6000)
        self.background("Writing engine snapshot", self.session.save_native_snapshot, done)

    # ================================================================ rendering
    def render_preview(self):
        s = self.session
        if s.doc.active_camera_id is None:
            self.statusBar().showMessage("Add a camera and make it the render camera first", 5000)
            return
        if s.engine is None:
            self.statusBar().showMessage("Engine not running — see the Engine indicator", 5000)
            return
        h = self.act(s.request_preview, None, lambda h: self.bridge.preview_finished.emit(h))
        if h is False:
            return
        # act() returns True when request_preview returned None, i.e. the request was queued
        self.preview.show_busy("Preview queued behind the one rendering (latest change wins)…" if h is True else
                               f"Rendering preview of frame {s.current_frame} (revision {s.doc.revision}) with "
                               f"{s.preview_engine()} · {s.doc.render['preview_samples']} samples…")
        if self.current_workspace not in ("Layout", "Model", "Animate"):
            self.center.setCurrentIndex(1)

    def _missing_guard(self) -> bool:
        miss = self.session.missing_assets()
        if not miss:
            return True
        names = ", ".join(m["name"] for m in miss[:5])
        r = QMessageBox.warning(self, "Missing assets", f"{len(miss)} asset(s) are missing ({names}). Missing textures "
                                "render as a magenta/black checker.\n\nRender anyway?", QMessageBox.Yes | QMessageBox.No)
        return r == QMessageBox.Yes

    def render_still(self):
        if self._missing_guard():
            job = self.act(self.session.render_still)
            if job and job is not True:
                self.d_jobs.raise_()

    def render_animation(self):
        if self._missing_guard():
            job = self.act(self.session.render_animation)
            if job and job is not True:
                self.d_jobs.raise_()

    def cancel_job(self, job):
        self.session.render.cancel(job)

    def cancel_running(self):
        for j in self.session.render.jobs.values():
            if self.session.render.is_running(j):
                self.cancel_job(j)

    def assemble_video(self, job):
        bg = self.session.doc.render["video_background"]
        dlg = VideoDialog(self, job, bg)
        if not dlg.exec():
            return
        bgs = dlg.background_srgb()

        def done(res, exc):
            if exc is not None:
                DiagnosticsDialog(self, "Video", f"Video assembly failed: {exc}", [], ok=False).exec()
                return
            p = res.probe
            DiagnosticsDialog(self, "Video", f"Wrote and verified {res.path.name}", [],
                              [f"Encoder: {res.encoder}", f"ffprobe: {p['codec']} {p['width']}×{p['height']} {p['pix_fmt']}, "
                               f"{p['frames']} frames at {p['frame_rate']} fps, {p['duration_s']:.3f} s",
                               f"Colour tags: primaries {p['color_primaries']}, transfer {p['color_transfer']}, matrix "
                               f"{p['color_space']}, range {p['color_range']}", str(res.path)]).exec()
        self.background("Assembling video", lambda: self.session.assemble_video(job, background_srgb=bgs), done)

    def probe_eevee(self):
        if self.session.engine is None:
            self.statusBar().showMessage("Engine not running", 4000)
            return

        def done(res, exc):
            msg = f"EEVEE: {'available (' + str(res.get('seconds')) + ' s probe)' if res and res.get('available') else 'unavailable — ' + (res or {}).get('reason', str(exc))}"
            self.statusBar().showMessage(msg, 10000)
            self.session.log("app", "info", msg)
            self.props.refresh()
        self.background("Probing EEVEE in a disposable worker", lambda: self.session.engine.probe_engine("eevee"), done)

    # ================================================================ project lifecycle
    def _confirm_discard(self) -> bool:
        if not self.session.dirty:
            return True
        r = QMessageBox.question(self, "Unsaved changes", "Save changes to the current project?",
                                 QMessageBox.Save | QMessageBox.Discard | QMessageBox.Cancel)
        if r == QMessageBox.Save:
            return self.save()
        return r == QMessageBox.Discard

    def new_project(self):
        if self._confirm_discard():
            self.session.new_project("Untitled")
            self.statusBar().showMessage("New project", 3000)

    def open_project(self, path: str | None = None):
        if not self._confirm_discard():
            return
        if path is None:
            path = QFileDialog.getExistingDirectory(self, f"Open project folder (*{EXTENSION})")
        if not path:
            return
        try:
            res = self.session.open_project(Path(path))
        except ProjectError as e:
            QMessageBox.critical(self, "Cannot open project", str(e))
            return
        self.viewport.frame_selected(all_objects=True)
        msgs = res.warnings[:]
        if res.missing_assets:
            DiagnosticsDialog(self, "Missing assets", f"{len(res.missing_assets)} asset(s) could not be found",
                              [{"severity": "error", "code": "missing_asset",
                                "message": f"{m['name']} ({m['path']}) used by {', '.join(m['used_by']) or 'nothing'}"}
                               for m in res.missing_assets],
                              ["Use File ▸ Assets and missing files… to relink them."], ok=False).exec()
        interrupted = [j for j in self.session.render.jobs.values() if j.state == "interrupted"]
        for j in self.session.render.jobs.values():
            self.jobs.update_job(j)
        if interrupted:
            msgs.append(f"{len(interrupted)} interrupted render job(s) found — resume them in Jobs & Output")
        self.statusBar().showMessage(f"Opened {Path(path).name}" + (f" · {msgs[0]}" if msgs else ""), 8000)

    def _thumbnail(self) -> bytes | None:
        try:
            from PySide6.QtCore import QBuffer, QIODevice
            img = self.viewport.grabFramebuffer() if hasattr(self.viewport, "grabFramebuffer") else self.viewport.grab().toImage()
            img = img.scaledToWidth(480, Qt.SmoothTransformation)
            buf = QBuffer()
            buf.open(QIODevice.WriteOnly)
            img.save(buf, "PNG")
            return bytes(buf.data())
        except Exception:
            return None

    def save(self) -> bool:
        if self.session.path is None:
            return self.save_as()
        try:
            man = self.session.save(thumbnail_png=self._thumbnail())
        except ProjectError as e:
            QMessageBox.critical(self, "Save failed", str(e))
            return False
        self.statusBar().showMessage(f"Saved {self.session.path.name} (generation {man['generation']}, revision "
                                     f"{man['revision']})", 5000)
        self._update_save_label()
        return True

    def save_as(self) -> bool:
        path, _ = QFileDialog.getSaveFileName(self, "Save project as", f"{self.session.doc.name}{EXTENSION}",
                                              f"AUREOM CGI project (*{EXTENSION})")
        if not path:
            return False
        p = Path(path)
        if p.suffix != EXTENSION:
            p = p.with_suffix(EXTENSION)
        if p.exists() and (p / "manifest.json").exists():
            try:
                from ..project.store import read_manifest
                if read_manifest(p)["project_id"] != self.session.doc.project_id:
                    QMessageBox.critical(self, "Save as", "That folder holds a different project.")
                    return False
            except ProjectError:
                pass
        if self.session.doc.name == "Untitled":
            self.session.doc.name = p.stem
        try:
            self.session.save(p, thumbnail_png=self._thumbnail())
        except ProjectError as e:
            QMessageBox.critical(self, "Save failed", str(e))
            return False
        self._update_save_label()
        return True

    def _autosave_tick(self):
        try:
            self.session.autosave_tick()
        except Exception as e:
            self.session.log("app", "error", f"autosave failed: {e}")

    def check_recovery(self, startup: bool = False):
        from ..project.recovery import discard, find_recoverable
        cands = find_recoverable(self.session.record.session_id if self.session.record else None)
        if not cands:
            if not startup:
                QMessageBox.information(self, "Recovery", "No unsaved autosaved work was found.")
            return
        dlg = RecoveryDialog(self, cands)
        if dlg.exec() and dlg.choice:
            what, cand = dlg.choice
            if what == "recover":
                try:
                    res = self.session.recover(cand)
                except ProjectError as e:
                    QMessageBox.critical(self, "Recovery failed", str(e))
                    return
                self.viewport.frame_selected(all_objects=True)
                self.statusBar().showMessage(f"Recovered revision {res.document.revision} from autosave — save to keep it", 10000)
            else:
                discard(cand)

    def engine_dialog(self):
        e = self.session.engine
        dlg = EngineDialog(self, self.session.engine_config, e.info if e else None, self.session.engine_error)
        if dlg.exec() and dlg.result_config:
            if self.session.engine:
                self.session.engine.stop()
                self.session.engine = None
            self.session.engine_config = dlg.result_config
            self.engine_btn.setText("Engine: starting…")
            self.start_engine()

    # ================================================================ misc
    def undo(self):
        self.act(self.session.history.undo)

    def redo(self):
        self.act(self.session.history.redo)

    def about(self):
        e = self.session.engine
        QMessageBox.about(self, "About AUREOM CGI",
                          f"<h3>AUREOM CGI — 3D Creation Studio {__version__}</h3>"
                          "<p>Desktop modelling, materials, lighting, animation and rendering. Rendering is performed by "
                          "Blender running as a separate engine process.</p>"
                          f"<p>Engine: {e.info['blender_version_string'] if e and e.info else 'not running'}<br>"
                          f"Viewport: {getattr(self.viewport, 'gl_info', self.viewport.backend_name)}</p>"
                          "<p>Blender is © the Blender Foundation (GPL). Qt for Python is LGPLv3. See LICENSING.md.</p>")

    def shortcuts_help(self):
        rows = [("Ctrl+N / Ctrl+O / Ctrl+S", "New / open / save"), ("Ctrl+Z / Ctrl+Shift+Z", "Undo / redo"),
                ("Shift+D, Delete, F2", "Duplicate (then move), delete, rename"),
                ("G / R / S then X/Y/Z", "Move / rotate / scale in the viewport; Enter or click confirms, Esc cancels"),
                ("Ctrl (while transforming)", "Toggle snapping"), ("MMB/RMB drag, Shift+drag, wheel", "Orbit, pan, zoom"),
                ("Alt+LMB drag", "Orbit (trackpads)"), ("F / Home", "Frame selected / all"),
                ("Numpad 1 3 7 / 5 / 0", "Front, right, top / ortho / look through render camera"),
                ("Space, ←/→, ↑/↓", "Play, step frames, jump keyframes"), ("I", "Insert transform keyframes"),
                ("F9 / F12 / Ctrl+F12", "Preview / render still / render animation"),
                ("Ctrl+1…6", "Workspaces"), ("Ctrl+Shift+R", "Reset workspace layout"),
                ("Ctrl+P / Alt+P", "Parent to active / clear parent")]
        html = "<table cellspacing=6>" + "".join(f"<tr><td><b>{a}</b></td><td>{b}</td></tr>" for a, b in rows) + "</table>"
        QMessageBox.information(self, "Keyboard shortcuts", html)

    def closeEvent(self, ev):
        if not self._confirm_discard():
            ev.ignore()
            return
        self._closing = True
        self._save_settings()
        self.play_timer.stop()
        self.bridge.detach()
        self.session.close()
        ev.accept()
