"""OpenGL viewport rendering check (needs a display with OpenGL 3.3, e.g. Xvfb + Mesa).

  xvfb-run -a pytest tests/test_gl_viewport.py
"""
import os

import pytest

if not os.environ.get("DISPLAY") or os.environ.get("QT_QPA_PLATFORM") == "offscreen":
    pytest.skip("needs a display with OpenGL (run under xvfb-run)", allow_module_level=True)

from PySide6.QtGui import QColor, QSurfaceFormat  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

pytestmark = pytest.mark.gui


def test_gl_viewport_draws_shaded_geometry_and_selection_outline():
    from aureom_cgi.ui.viewport.gl_viewport import GLViewport
    QSurfaceFormat.setDefaultFormat(GLViewport.default_format())
    app = QApplication.instance() or QApplication([])
    from aureom_cgi.app.session import AppSession
    from aureom_cgi.ui.main_window import MainWindow
    s = AppSession(engine_config=None, register_session=False, discover=False)
    w = MainWindow(s, use_gl=True)
    w.resize(1200, 800)
    w.show()
    app.processEvents()
    vp = w.viewport
    assert vp.backend_name == "OpenGL"
    c = s.editor.add_primitive("cube")
    m = s.editor.create_material("Red", base_color=[0.8, 0.02, 0.02])
    s.editor.assign_material([c], m)
    s.selection.set([c], c)
    vp.cam.target, vp.cam.distance = [0, 0, 0], 3.0
    for _ in range(3):
        vp.repaint()
        app.processEvents()
    img = vp.grabFramebuffer()
    assert vp.failed is None, vp.failed
    red = 0
    cx, cy = img.width() // 2, img.height() // 2
    for x in range(cx - 120, cx + 120, 3):
        for y in range(cy - 120, cy + 120, 3):
            p = QColor(img.pixel(x, y))
            red += p.red() > 2 * p.green() and p.red() > 60
    assert red > 500                                                        # lit red cube in the middle
    cobalt = 0
    for x in range(0, img.width(), 2):
        for y in range(0, img.height(), 4):
            p = QColor(img.pixel(x, y))
            if p.blue() > 180 and p.red() < 110 and p.green() < 160:
                cobalt += 1
    assert cobalt > 30                                                      # selection outline present
    s.history.mark_saved()
    w.close()
