"""Desktop entry point: ``aureom-cgi`` / ``python -m aureom_cgi``."""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def build_parser():
    ap = argparse.ArgumentParser(prog="aureom-cgi", description="AUREOM CGI — 3D Creation Studio")
    ap.add_argument("project", nargs="?", help="project folder (*.aureomcgi) to open")
    ap.add_argument("--engine", help="Blender executable or bpy interpreter (overrides settings)")
    ap.add_argument("--engine-kind", choices=("blender", "bpy"), help="kind of --engine (guessed if omitted)")
    ap.add_argument("--software-viewport", action="store_true", help="use the QPainter viewport instead of OpenGL")
    ap.add_argument("--no-recovery-prompt", action="store_true")
    return ap


def main(argv=None):
    args = build_parser().parse_args(argv)
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication, QSurfaceFormat
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(Qt.HighDpiScaleFactorRoundingPolicy.PassThrough)
    from .viewport.gl_viewport import GLViewport
    QSurfaceFormat.setDefaultFormat(GLViewport.default_format())
    app = QApplication(sys.argv[:1])
    app.setApplicationName("AUREOM CGI")
    app.setOrganizationName("Aureom")
    app.setStyle("Fusion")
    from . import theme
    app.setPalette(theme.palette())
    app.setFont(theme.ui_font())
    app.setStyleSheet(theme.stylesheet())

    from ..app.session import AppSession
    from ..engine.config import EngineConfig, _guess_kind
    cfg = None
    if args.engine:
        cfg = EngineConfig(args.engine_kind or _guess_kind(args.engine), args.engine, source="command line")
    session = AppSession(cfg) if cfg else AppSession()
    use_gl = not args.software_viewport and app.platformName() not in ("offscreen", "minimal")
    from .main_window import MainWindow
    win = MainWindow(session, use_gl=use_gl)
    win.show()
    from PySide6.QtCore import QTimer
    if not args.no_recovery_prompt:
        QTimer.singleShot(300, lambda: win.check_recovery(startup=True))
    QTimer.singleShot(50, win.start_engine)
    if args.project:
        QTimer.singleShot(400, lambda: win.open_project(str(Path(args.project).resolve())))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
