# AUREOM CGI — 3D Creation Studio

A desktop application for modelling, materials, lighting, animation and
rendering. The interface is an original PySide6 application with an
interactive OpenGL viewport. Geometry evaluation, rendering, import and export
are performed by **Blender running as separately managed worker processes**,
driven through a typed, versioned JSON protocol.

**Create scene → model objects → assign materials → position lights and cameras → animate → render → export.**

![Layout workspace](docs/screenshots/01_layout_workspace.png)

| Final still (Cycles, 96 spp + OIDN) | Rendered turntable |
|---|---|
| ![Arcadium still](examples/arcadium/arcadium_still.png) | [arcadium_turntable.mp4](examples/arcadium/arcadium_turntable.mp4) — 48 frames, 24 fps, 960×540 H.264, verified with ffprobe |

## Highlights

* **Authoritative document, derived engine state.** Every edit is an undoable
  patch that bumps a scene revision; Blender scenes are rebuilt from immutable
  snapshots; results for outdated revisions are rejected, not applied.
* **One set of conventions everywhere.** The primitive generators, transform
  maths and animation evaluator are shared, stdlib-only modules imported by
  both the GUI and the Blender worker; a test proves the application's world
  matrices, animated values, lens and frame rate equal Blender's.
* **Separate processes.** A scene worker and a preview worker for interactive
  work, plus one worker process per render job; crashes are detected and
  workers restart; cancelled renders clean up and resume only missing frames.
* **Verified output.** A render is complete only after every frame file is
  found and validated; videos are checked with ffprobe for size, frame count,
  frame rate and duration.
* **Safe projects.** `.aureomcgi` bundles of JSON validated by JSON Schema,
  atomic generational saves with checksums, autosave and crash recovery,
  migrations, missing-asset reporting and relinking. No pickle, no script
  execution.

## Quick start

Requirements: Python ≥ 3.11, a Blender engine (4.2 LTS or newer — verified
with 4.5.17 LTS and 5.2.5 LTS), FFmpeg for MP4 export.

```bash
cd aureom-cgi && python3 -m venv .venv && . .venv/bin/activate
```

```bash
pip install -r requirements.txt && pip install -e .
```

Engine — either point at an installed Blender:

```bash
export AUREOM_ENGINE=/path/to/blender
```

or create a managed `bpy` engine (Python 3.11 for Blender 4.5 LTS):

```bash
python3.11 scripts/setup_bpy_engine.py --version 4.5.17
```

Launch the desktop application:

```bash
aureom-cgi
```

```bash
aureom-cgi --engine /path/to/blender path/to/Project.aureomcgi
```

Headless (check the engine, inspect or render a project):

```bash
aureom-cgi-headless check-engine
```

```bash
aureom-cgi-headless render path/to/Project.aureomcgi --animation --video
```

See [docs/ENGINE_SETUP.md](docs/ENGINE_SETUP.md) for details.

## The Arcadium Product Film demonstration

An original, fictional games-console enclosure (body, boolean-cut vent
recess with an arrayed set of vent fins, smoked glass panel, rubber feet,
illuminated light strip and copper power ring) on a studio floor, lit with a
three-point rig and a generated studio HDR, shot with a 50 mm camera, with a
48-frame turntable, an animated light pulse and a slow lens push-in.

```bash
python scripts/run_demo.py --engine /path/to/blender
```

```bash
python scripts/run_demo.py --engine ~/aureom-engine/bin/python --engine-kind bpy
```

It performs the twelve required steps — create project, add/transform
primitives, bevel and other modifiers, materials, lighting, camera,
keyframes, preview frames, save and reopen, final still, animation sequence,
playable video — plus a **missing-texture** case, **failed imports**, a
**cancelled** (then resumed) render, an **engine worker crash and restart**,
and **recovery after an application crash** (a real child process killed with
SIGKILL). Every step is verified and written to `demo_output/DEMO_REPORT.md`.
The committed results are in [examples/arcadium/](examples/arcadium/).

### Interface (captured from the demo project with `scripts/capture_screenshots.py`)

| | |
|---|---|
| ![Model](docs/screenshots/02_model_workspace_modifiers.png) **Model** — modifier stack (bevel + boolean), primitive dimensions, engine-evaluated geometry | ![Materials](docs/screenshots/03_materials_workspace.png) **Materials** — PBR values, colour vs data texture slots |
| ![Lighting](docs/screenshots/04_lighting_workspace.png) **Lighting** — three-point rig, Blender light units | ![Animate](docs/screenshots/05_animate_workspace_camera_view.png) **Animate** — keyframes, camera view with framing guides |
| ![Render](docs/screenshots/06_render_workspace_jobs.png) **Render** — validated jobs, final still, revision labelling | ![Preview](docs/screenshots/07_rendered_preview_tab.png) **Rendered preview** — engine output, explicitly not interactive |

Regenerate them with:

```bash
xvfb-run -a -s "-screen 0 1920x1080x24" python scripts/capture_screenshots.py --project demo_output/Arcadium.aureomcgi --engine /path/to/blender
```

## Tests

```bash
pip install -r requirements-dev.txt
```

```bash
QT_QPA_PLATFORM=offscreen pytest
```

```bash
AUREOM_ENGINE=/path/to/blender QT_QPA_PLATFORM=offscreen pytest
```

```bash
xvfb-run -a pytest tests/test_gl_viewport.py
```

The suite covers scene serialisation, transform composition, parenting, undo
and redo, stable identifiers, worker failure and restart, stale-result
rejection, animation evaluation, missing assets, render cancellation, output
validation, save/reopen consistency, the GUI (offscreen) and the OpenGL
viewport (pixel checks). Engine tests run only when `AUREOM_ENGINE` is set.
Results: [docs/VERIFICATION.md](docs/VERIFICATION.md).

## Documentation

| Document | Contents |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | process model, module boundaries, synchronisation and staleness, **coordinate conventions**, colour management, animation rules, undo bounds |
| [docs/WORKER_PROTOCOL.md](docs/WORKER_PROTOCOL.md) | `aureom.engine/1`: framing, messages, operations, error codes, cancellation, restarts |
| [docs/PROJECT_FORMAT.md](docs/PROJECT_FORMAT.md) | `.aureomcgi` layout, manifest, schemas, atomic saves, migrations, render job manifests |
| [docs/ENGINE_SETUP.md](docs/ENGINE_SETUP.md) | Blender executable vs `bpy` environment, versions, EEVEE probing, FFmpeg |
| [docs/PACKAGING.md](docs/PACKAGING.md) | PyInstaller build and distribution notes |
| [docs/STATUS.md](docs/STATUS.md) | implemented / integrated / tested / deferred |
| [docs/VERIFICATION.md](docs/VERIFICATION.md) | actual test and demonstration results |
| [LICENSING.md](LICENSING.md) | Blender/bpy (GPL), PySide6 (LGPL), FFmpeg, worker licence |

## Repository layout

```
aureom-cgi/
├── src/aureom_cgi/
│   ├── core/          document, entities, editor, history, animation, primitives, maths, procedural
│   ├── engine/        protocol, client, session, sync, snapshot, config
│   │   └── blender_worker/   runs inside Blender (GPL-3.0-or-later)
│   ├── project/       store, schemas, migrations, assets, recovery
│   ├── render/        jobs, validation, video
│   ├── app/           AppSession (shared by GUI, CLI, demo), headless CLI
│   ├── ui/            main window, panels, dialogs, theme, icons, viewport backends
│   └── demo/          Arcadium scene builder and generated assets
├── tests/             pytest suite + protocol-faithful fake worker
├── scripts/           run_demo.py, capture_screenshots.py, setup_bpy_engine.py
├── packaging/         PyInstaller spec and launcher
├── examples/arcadium/ demo project and verified outputs
└── docs/
```
