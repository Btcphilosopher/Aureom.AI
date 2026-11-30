#!/usr/bin/env python3
"""Open a project in the real desktop interface and capture each workspace.

  xvfb-run -a -s "-screen 0 1920x1080x24" python scripts/capture_screenshots.py \
      --project demo_output/Arcadium.aureomcgi --engine <blender or bpy python> --out docs/screenshots
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--project", required=True)
    ap.add_argument("--engine", required=True)
    ap.add_argument("--engine-kind", choices=("blender", "bpy"))
    ap.add_argument("--out", default=str(ROOT / "docs" / "screenshots"))
    ap.add_argument("--size", default="1680x1000")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("AUREOM_DATA_DIR", str(out.parent / ".screenshot-userdata"))

    from PySide6.QtCore import QTimer
    from PySide6.QtGui import QSurfaceFormat
    from PySide6.QtWidgets import QApplication
    from aureom_cgi.ui.viewport.gl_viewport import GLViewport
    QSurfaceFormat.setDefaultFormat(GLViewport.default_format())
    app = QApplication([])
    app.setStyle("Fusion")
    from aureom_cgi.ui import theme
    app.setPalette(theme.palette())
    app.setFont(theme.ui_font())
    app.setStyleSheet(theme.stylesheet())
    from aureom_cgi.app.session import AppSession
    from aureom_cgi.engine.config import EngineConfig, _guess_kind
    from aureom_cgi.ui.main_window import MainWindow

    s = AppSession(EngineConfig(args.engine_kind or _guess_kind(args.engine), args.engine), register_session=False)
    w = MainWindow(s, use_gl=True)
    W, H = (int(v) for v in args.size.split("x"))
    w.resize(W, H)
    w.show()
    w.start_engine()
    shots = []

    def by_name(name):
        return next(o.id for o in s.doc.objects.values() if o.name == name)

    def snap(name):
        app.processEvents()
        w.viewport.repaint()
        app.processEvents()
        p = out / f"{name}.png"
        w.grab().save(str(p))
        shots.append(p)
        print("captured", p, flush=True)

    def select(name, page=None):
        oid = by_name(name)
        s.selection.set([oid], oid)
        if page:
            w.props.show_page(page)
        w._refresh_panels()

    def orbit(yaw, pitch, dist, target=(0, 0, 0.04)):
        w.viewport.camera_view = False
        w.viewport.cam.target = list(target)
        w.viewport.cam.yaw, w.viewport.cam.pitch, w.viewport.cam.distance = yaw, pitch, dist
        w.viewport.update()

    steps = []
    steps.append(lambda: w.open_project(str(Path(args.project).resolve())))
    steps.append(lambda: (w.set_workspace("Layout"), select("Body", "Object"), orbit(28, 24, 0.85)))
    steps.append(lambda: snap("01_layout_workspace"))
    steps.append(lambda: (w.set_workspace("Model"), select("Body", "Modifiers"), orbit(150, 38, 0.6)))
    steps.append(lambda: snap("02_model_workspace_modifiers"))
    steps.append(lambda: (w.set_workspace("Materials"), select("Body", "Material"), orbit(-25, 18, 0.7)))
    steps.append(lambda: snap("03_materials_workspace"))
    steps.append(lambda: (w.set_workspace("Lighting"), select("Key Light", "Light"), orbit(20, 32, 3.2)))
    steps.append(lambda: snap("04_lighting_workspace"))

    def animate():
        w.set_workspace("Animate")
        pivot = by_name("Turntable Pivot")
        s.selection.set([pivot, by_name("Hero Camera")], pivot)
        w.props.show_page("Object")
        w.set_frame(13)
        w.viewport.camera_view = True
        w._refresh_panels()
    steps.append(animate)
    steps.append(lambda: snap("05_animate_workspace_camera_view"))

    def render_ws():
        w.set_workspace("Render")
        w.viewport.camera_view = False
        jobs = sorted(s.render.jobs.values(), key=lambda j: j.created_utc)
        for j in jobs:
            w.jobs.update_job(j)
        still = next((j for j in jobs if j.kind == "still" and j.state == "completed"), None)
        if still:
            p = still.frame_file(still.frames[0])
            w.preview.title.setText(f"Final still render — {p.name}")
            w.preview.show_result({"path": str(p), "engine": f"final {still.engine}", "samples": still.samples,
                                   "width": still.width, "height": still.height, "frame": still.frames[0],
                                   "seconds": 0.0, "revision": still.scene_revision, "diagnostics": []})
        w.d_jobs.raise_()
    steps.append(render_ws)
    steps.append(lambda: snap("06_render_workspace_jobs"))

    def preview_tab():
        w.set_workspace("Layout")
        w.center.setCurrentIndex(1)
        w.render_preview()
    steps.append(preview_tab)
    steps.append(lambda: None)
    steps.append(lambda: snap("07_rendered_preview_tab"))
    steps.append(lambda: (w.center.setCurrentIndex(0), select("Glass Panel", "Modifiers"), orbit(-40, 50, 0.55)))
    steps.append(lambda: snap("08_viewport_selection_gizmo"))

    delays = [2500, 2500, 6000, 1500, 6000, 1500, 4000, 1500, 4000, 1500, 4000, 1500, 3000, 1500, 14000, 1500, 3000]

    def run(i=0):
        if i >= len(steps):
            s.history.mark_saved()
            w.close()
            app.quit()
            return
        steps[i]()
        QTimer.singleShot(delays[i] if i < len(delays) else 2000, lambda: run(i + 1))

    QTimer.singleShot(1500, run)
    app.exec()
    print(f"{len(shots)} screenshots in {out}")


if __name__ == "__main__":
    main()
