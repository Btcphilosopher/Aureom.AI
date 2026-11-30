"""Desktop interface tests (Qt offscreen platform, software viewport)."""
import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets")
from PySide6.QtCore import QPoint, QPointF, Qt  # noqa: E402
from PySide6.QtGui import QMouseEvent  # noqa: E402
from PySide6.QtTest import QTest  # noqa: E402

pytestmark = pytest.mark.gui


@pytest.fixture(scope="module")
def qapp():
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])
    from aureom_cgi.ui import theme
    app.setStyleSheet(theme.stylesheet())
    return app


@pytest.fixture
def win(qapp, tmp_path):
    from aureom_cgi.app.session import AppSession
    from aureom_cgi.ui.main_window import MainWindow
    s = AppSession(engine_config=None, register_session=False, discover=False)
    w = MainWindow(s, use_gl=False)
    w.resize(1400, 900)
    w.show()
    qapp.processEvents()
    yield w
    s.history.mark_saved()
    w.close()


def flush(qapp, w):
    qapp.processEvents()
    w._refresh_panels()
    qapp.processEvents()


def test_window_layout_and_identity(win, qapp):
    assert win.viewport.backend_name == "software"
    assert [win.ws_tabs.tabText(i) for i in range(win.ws_tabs.count())] == \
        ["Layout", "Model", "Materials", "Lighting", "Animate", "Render"]
    titles = {d.windowTitle() for d in (win.d_create, win.d_outliner, win.d_props, win.d_timeline, win.d_jobs)}
    assert titles == {"CREATE & MODEL", "SCENE", "PROPERTIES", "TIMELINE", "JOBS & OUTPUT"}
    assert "not configured" in win.engine_btn.text()
    assert win.center.tabText(1) == "Rendered preview"


def test_create_select_undo_through_actions(win, qapp):
    s = win.session
    win.add_primitive("cube")
    flush(qapp, win)
    oid = s.selection.active
    assert s.doc.objects[oid].name == "Cube"
    names = [win.outliner.tree.topLevelItem(0).child(i).text(0)
             for i in range(win.outliner.tree.topLevelItem(0).childCount())]
    assert "Cube" in names
    assert win.a_undo.isEnabled() and win.a_undo.text() == "Undo Add Cube"
    win.a_undo.trigger()
    flush(qapp, win)
    assert oid not in s.doc.objects and win.a_redo.isEnabled()
    win.a_redo.trigger()
    assert oid in s.doc.objects


def test_properties_numeric_entry_edits_document(win, qapp):
    s = win.session
    win.add_primitive("sphere")
    flush(qapp, win)
    page = win.props.pages["Object"]
    page.refresh()
    page.loc.fields[2].setValue(1.25)
    assert s.doc.objects[s.selection.active].transform.location[2] == pytest.approx(1.25)
    page.rot.fields[0].setValue(30)
    assert s.doc.objects[s.selection.active].transform.rotation[0] == pytest.approx(30)


def test_modal_move_is_one_undo_step_and_escape_restores(win, qapp):
    s = win.session
    win.add_primitive("cube")
    flush(qapp, win)
    oid = s.selection.active
    vp = win.viewport
    vp.setFocus()
    n = len(s.history.undo_stack)
    vp.start_modal("move")
    vp._modal["mouse0"] = QPointF(200, 200)
    for x in range(200, 300, 10):
        vp._update_modal(QPointF(x, 200), Qt.NoModifier)
    QTest.keyClick(vp, Qt.Key_Return)
    assert len(s.history.undo_stack) == n + 1
    moved = s.doc.objects[oid].transform.location
    assert any(abs(v) > 1e-6 for v in moved)
    vp.start_modal("rotate")
    vp._modal["mouse0"] = QPointF(100, 300)
    vp._update_modal(QPointF(300, 100), Qt.NoModifier)
    QTest.keyClick(vp, Qt.Key_Escape)
    assert s.doc.objects[oid].transform.location == moved and s.doc.objects[oid].transform.rotation == [0, 0, 0]
    assert len(s.history.undo_stack) == n + 1


def test_axis_constraint_and_locked_objects(win, qapp):
    s = win.session
    win.add_primitive("cube")
    oid = s.selection.active
    vp = win.viewport
    vp.start_modal("move")
    vp._modal["axis"] = "z"
    vp._modal["mouse0"] = QPointF(300, 300)
    vp._update_modal(QPointF(300, 200), Qt.NoModifier)
    vp._end_modal(True)
    loc = s.doc.objects[oid].transform.location
    assert loc[0] == pytest.approx(0, abs=1e-9) and loc[1] == pytest.approx(0, abs=1e-9) and loc[2] != 0
    s.editor.set_flag([oid], "locked", True)
    n = len(s.history.undo_stack)
    vp.start_modal("move")
    assert vp._modal is None and len(s.history.undo_stack) == n


def test_viewport_click_picks_object(win, qapp):
    s = win.session
    win.add_primitive("cube")
    oid = s.selection.active
    s.selection.set([])
    vp = win.viewport
    vp.cam.target, vp.cam.distance = [0, 0, 0], 4.0
    vp.rebuild()
    c = QPointF(vp.width() / 2, vp.height() / 2)
    for kind in (QMouseEvent.Type.MouseButtonPress, QMouseEvent.Type.MouseButtonRelease):
        ev = QMouseEvent(kind, c, vp.mapToGlobal(c), Qt.LeftButton, Qt.LeftButton, Qt.NoModifier)
        (vp.mousePressEvent if kind == QMouseEvent.Type.MouseButtonPress else vp.mouseReleaseEvent)(ev)
    assert s.selection.active == oid
    far = QPointF(5, 5)
    vp.mousePressEvent(QMouseEvent(QMouseEvent.Type.MouseButtonPress, far, vp.mapToGlobal(far), Qt.LeftButton,
                                   Qt.LeftButton, Qt.NoModifier))
    vp.mouseReleaseEvent(QMouseEvent(QMouseEvent.Type.MouseButtonRelease, far, vp.mapToGlobal(far), Qt.LeftButton,
                                     Qt.LeftButton, Qt.NoModifier))
    assert s.selection.ids == []


def test_timeline_keys_and_playback_clock(win, qapp):
    s = win.session
    win.add_primitive("cube")
    win.insert_keys()
    win.set_frame(24)
    s.editor.set_transform(s.selection.active, location=[0, 0, 2])
    win.insert_keys()
    flush(qapp, win)
    rows = win.timeline.keys.rows()
    assert len(rows) == 3 and all(len(t.keys) == 2 for _, t in rows)
    win.set_frame(1)
    win.jump_key(1)
    assert s.current_frame == 24
    win.toggle_play()
    assert win.playing
    qapp.processEvents()
    win._play["t0"] -= 0.5           # half a second of wall-clock time has elapsed
    win._play_tick()
    assert s.current_frame == 24 + 12          # playback resumes from the current frame at 24 fps
    win.toggle_play()
    assert not win.playing


def test_workspaces_switch_pages_and_reset(win, qapp):
    win.set_workspace("Materials")
    assert win.props.PAGES[win.props.currentIndex()][0] == "Material"
    win.set_workspace("Render")
    assert win.props.PAGES[win.props.currentIndex()][0] == "Render" and win.center.currentIndex() == 1
    win.d_create.hide()
    win.set_workspace("Layout")
    win.reset_workspace()
    assert win.d_create.isVisible()


def test_three_point_and_camera_from_view(win, qapp):
    s = win.session
    win.add_primitive("cube")
    win.three_point()
    kinds = sorted(o.light["kind"] for o in s.doc.objects.values() if o.type == "light")
    assert kinds == ["area", "area", "spot"]
    win.add_camera()
    assert s.doc.active_camera_id is not None
    win._update_actions()
    assert win.a_still.isEnabled() and win.a_anim.isEnabled()


def test_errors_are_reported_not_raised(win, qapp):
    s = win.session
    win.add_primitive("cube")
    a = s.selection.active
    win.add_primitive("sphere")
    b = s.selection.active
    s.editor.set_parent([b], a)
    s.selection.set([a, b], b)
    assert win.act(s.editor.set_parent, [a], b) is False                 # cycle -> reported
    assert "cycle" in win.statusBar().currentMessage()


def test_every_enabled_menu_action_runs(win, qapp, monkeypatch):
    """Smoke test: trigger every enabled action that does not open a modal
    dialog; none may raise."""
    s = win.session
    win.add_primitive("cube")
    win.add_primitive("torus")
    modal = {"Open project…", "Save", "Save as…", "Import model (glTF/GLB/OBJ)…", "Export selection or scene…",
             "Assets and missing files…", "Recover autosaved work…", "Engine settings…", "Quit", "Rename…",
             "About AUREOM CGI", "Keyboard shortcuts", "Procedural tools…", "New project", "Duplicate",
             "Write engine snapshot (.blend)", "Probe EEVEE availability"}
    triggered = 0
    for a in win.findChildren(type(win.a_undo)):
        if not a.isEnabled() or a.menu() is not None or a.text() in modal or a.isSeparator() or not a.text():
            continue
        a.trigger()
        qapp.processEvents()
        if win.viewport._modal is not None:
            win.viewport._end_modal(False)
        if win.playing:
            win.toggle_play()
        triggered += 1
    assert triggered > 40
