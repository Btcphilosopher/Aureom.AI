# Engine setup (Blender)

AUREOM CGI does not bundle Blender. It launches a separately installed engine
as worker processes. Two kinds are supported:

| Kind | What it is | When to use |
|---|---|---|
| `blender` | An official Blender executable from blender.org (or a distribution package) | Recommended for desktops; GPU rendering and EEVEE work as in Blender |
| `bpy` | A dedicated virtual environment containing the Blender Foundation's official `bpy` wheel from PyPI | Headless/servers/CI; no GUI Blender needed |

Never install `bpy` into the application's own environment: the GUI must not
import Blender, and each `bpy` release requires one specific Python version.

## Supported versions

* Minimum: Blender **4.2 LTS**.
* Verified in this repository: **Blender 4.5.17 LTS** (bpy, Python 3.11) and
  **Blender 5.2.5 LTS** (bpy, Python 3.13): full integration suite passing on both.
* Version differences handled in `engine/blender_worker/compat.py`: EEVEE engine
  id (`BLENDER_EEVEE_NEXT` in 4.2–4.5, `BLENDER_EEVEE` in 5.x), boolean fast
  solver (`FAST` → `FLOAT`), `Material.use_nodes` deprecation, normals API
  (`corner_normals` vs `calc_normals_split`), auto-smooth API.

| bpy release | Python | Blender support |
|---|---|---|
| 4.2.x – 5.0.x | 3.11 | 4.5 LTS supported until July 2027 |
| 5.1.x – 5.3.x | 3.13 | 5.2 LTS |

## Option A — Blender executable

1. Install Blender 4.5 LTS or 5.2 LTS from blender.org.
2. Point the application at it: *File ▸ Engine settings…*, or
   `AUREOM_ENGINE=/path/to/blender`, or `aureom-cgi --engine /path/to/blender`.
   Common locations are auto-detected (`blender` on `PATH`,
   `/Applications/Blender.app/Contents/MacOS/Blender`,
   `C:\Program Files\Blender Foundation\Blender 4.5\blender.exe`).

## Option B — managed `bpy` environment

```bash
python3.11 scripts/setup_bpy_engine.py --version 4.5.17
```

or, for 5.2 LTS:

```bash
python3.13 scripts/setup_bpy_engine.py --version 5.2.5
```

This creates `<user data>/AureomCGI/engines/bpy-<version>/`, installs the wheel
(≈ 400 MB), verifies it with a `hello` request, and the application then
discovers it automatically. Manual equivalent:

```bash
python3.11 -m venv ~/aureom-engine && ~/aureom-engine/bin/pip install bpy==4.5.17
```

```bash
export AUREOM_ENGINE=~/aureom-engine/bin/python AUREOM_ENGINE_KIND=bpy
```

Headless Linux needs Mesa's EGL runtime (`libegl1`) for Qt; Blender's EEVEE
additionally needs a working EGL/GPU.

## Verify

```bash
aureom-cgi-headless --engine /path/to/blender check-engine
```

prints the Blender version and capabilities (selectable render engines,
OpenImageDenoise, view transforms, import/export support, script
auto-execution — which must be `false`).

## Render engines

* **Cycles** (CPU by default; set `AUREOM_CYCLES_DEVICE=GPU` to let Blender use a
  configured GPU device) is used for final renders and, at low samples with
  OpenImageDenoise, for fast previews.
* **EEVEE** is used for previews (`preview engine = auto`) only after *Render ▸
  Probe EEVEE availability* succeeds in a disposable worker. Without a GPU/EGL,
  Blender aborts the process when EEVEE initialises (observed exit code 134);
  on llvmpipe the first EEVEE render took ~37 s for shader compilation.
* **Workbench** is selectable for solid previews.

## FFmpeg

MP4 assembly uses the `ffmpeg` and `ffprobe` executables on `PATH` (or
`AUREOM_FFMPEG` / `AUREOM_FFPROBE`). Encoder preference: libx264,
libopenh264, platform hardware encoders, mpeg4. Verified with FFmpeg 6.1.1.
