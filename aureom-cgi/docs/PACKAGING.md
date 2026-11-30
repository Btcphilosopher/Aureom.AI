# Packaging

## What is packaged

* The application (PySide6 GUI + pure-Python core) as a PyInstaller
  **one-folder** build. Qt remains separate shared libraries, which keeps LGPL
  relinking possible.
* The Blender worker scripts and the stdlib-only modules they import, as
  **plain source files** under `worker_src/`. Blender's own interpreter runs
  them; they are not frozen.

## What is not packaged

* **Blender** (or a `bpy` environment): installed separately by the user.
  The first-run *Engine settings* dialog, auto-detection and
  `scripts/setup_bpy_engine.py` cover setup.
* **FFmpeg**: the user's `ffmpeg`/`ffprobe` are used if present; without them,
  everything except MP4 assembly works.

## Build

```bash
python -m venv .venv && . .venv/bin/activate
```

```bash
pip install -r requirements-dev.txt
```

```bash
pyinstaller packaging/aureom_cgi.spec --noconfirm
```

The result is `dist/AUREOM-CGI/aureom-cgi` (or `.exe`; `AUREOM CGI.app` on macOS).
In a frozen build `engine/config.py` detects `sys.frozen` and launches the
worker from `<bundle>/worker_src/` (copied there by the spec). Set
`AUREOM_ENGINE` or use *Engine settings* to choose Blender.

## Platform notes

| Platform | Notes |
|---|---|
| Windows | Workers are started with `CREATE_NO_WINDOW`; Blender is usually in `C:\Program Files\Blender Foundation\Blender 4.5\`. |
| macOS | Point the engine at `/Applications/Blender.app/Contents/MacOS/Blender`. Sign and notarise the `.app`; Blender has its own signature. |
| Linux | Needs `libegl1` and the xcb runtime libraries for Qt; for a headless engine, the `bpy` route avoids a GUI Blender. |

## Licence obligations when distributing

See `LICENSING.md`: ship the LGPL/GPL texts for PySide6/Qt, keep Qt as
replaceable shared libraries (or hold a Qt commercial licence), ship the
worker sources under GPL-3.0-or-later, and do not bundle Blender or FFmpeg
unless you take on their licences for that distribution.

## Verified here

On Linux x86_64 (Python 3.13.18, PySide6 6.11.3, PyInstaller 6.22.3) the spec
built a 203 MB one-folder bundle. The frozen `aureom-cgi` binary started under
Xvfb, created the OpenGL 4.5 viewport, and launched its scene and preview
workers from `_internal/worker_src/` against a Blender 4.5.17 LTS `bpy`
engine (engine indicator green). The first build attempt found a real defect
— the package `__main__.py` uses a relative import, which a frozen entry
script cannot — fixed by `packaging/launch.py`. Windows and macOS builds were
not attempted.
