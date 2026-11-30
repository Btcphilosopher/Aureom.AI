"""AUREOM CGI — 3D Creation Studio.

This package must stay importable without PySide6 or Blender so that the
shared, stdlib-only modules (``core.ids``, ``core.math3d``, ``core.primitives``,
``core.animation``, ``engine.protocol``) can be imported by the Blender worker
process running inside Blender's own Python interpreter.
"""

__version__ = "0.9.0"
APP_NAME = "AUREOM CGI"
APP_TITLE = "AUREOM CGI — 3D Creation Studio"
