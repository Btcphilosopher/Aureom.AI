# PyInstaller spec for AUREOM CGI (one-folder build; Qt stays as separate
# shared libraries, which keeps LGPL relinking possible).
#
#   pip install -r requirements.txt pyinstaller==6.22.3
#   pyinstaller packaging/aureom_cgi.spec --noconfirm
#
# Blender is NOT bundled: users install it (or a bpy environment) separately.
# The Blender worker scripts are shipped as plain data files because they are
# executed by Blender's own interpreter, not by the frozen application.
import os
from pathlib import Path

ROOT = Path(SPECPATH).parent
SRC = ROOT / "src"

datas = [
    (str(SRC / "aureom_cgi" / "project" / "schemas"), "aureom_cgi/project/schemas"),
    # Worker + the stdlib-only modules it imports, as source files for Blender to run:
    (str(SRC / "aureom_cgi" / "engine" / "blender_worker"), "worker_src/aureom_cgi/engine/blender_worker"),
    (str(SRC / "aureom_cgi" / "engine" / "protocol.py"), "worker_src/aureom_cgi/engine"),
    (str(SRC / "aureom_cgi" / "engine" / "__init__.py"), "worker_src/aureom_cgi/engine"),
    (str(SRC / "aureom_cgi" / "__init__.py"), "worker_src/aureom_cgi"),
]
for mod in ("__init__.py", "ids.py", "math3d.py", "params.py", "primitives.py", "animation.py"):
    datas.append((str(SRC / "aureom_cgi" / "core" / mod), "worker_src/aureom_cgi/core"))

a = Analysis(
    [str(ROOT / "packaging" / "launch.py")],
    pathex=[str(SRC)],
    datas=datas,
    hiddenimports=["PySide6.QtOpenGL", "PySide6.QtOpenGLWidgets", "PySide6.QtSvg", "jsonschema"],
    excludes=["bpy", "tkinter", "PySide6.QtWebEngineCore", "PySide6.QtQuick3D", "PySide6.Qt3DCore"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, [], exclude_binaries=True, name="aureom-cgi", console=False,
          icon=None, disable_windowed_traceback=False)
coll = COLLECT(exe, a.binaries, a.datas, strip=False, upx=False, name="AUREOM-CGI")
app = BUNDLE(coll, name="AUREOM CGI.app", bundle_identifier="ai.aureom.cgi") if os.sys.platform == "darwin" else None
