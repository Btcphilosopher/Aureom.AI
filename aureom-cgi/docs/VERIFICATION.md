# Verification results

Actual results from this repository's environment. Nothing here is
projected; every figure comes from a run.

## Environment

| Item | Value |
|---|---|
| OS | Linux 6.18 x86_64, 4 CPU cores, no GPU (Mesa llvmpipe for OpenGL under Xvfb) |
| Application | Python 3.13.18, PySide6 6.11.3, NumPy 2.5.5, jsonschema 4.26.0 |
| Engine A | Blender **4.5.17 LTS** via the official `bpy` wheel in an isolated Python 3.11.18 venv |
| Engine B | Blender **5.2.5 LTS** via the official `bpy` wheel in an isolated Python 3.13.18 venv |
| Video | FFmpeg 6.1.1 (libx264) |
| Packaging | PyInstaller 6.22.3 |

## Automated tests

```bash
QT_QPA_PLATFORM=offscreen AUREOM_ENGINE=<bpy-4.5 python> AUREOM_ENGINE_KIND=bpy pytest
```

**126 passed, 1 skipped** (34 s) — the skip is the OpenGL test, which needs a display:

```bash
xvfb-run -a pytest tests/test_gl_viewport.py
```

**1 passed.**

```bash
AUREOM_ENGINE=<bpy-5.2 python> AUREOM_ENGINE_KIND=bpy pytest tests/test_engine_integration.py
```

**10 passed** (23 s) on Blender 5.2.5 LTS.

Without an engine configured, the engine tests skip: 116 passed, 11 skipped.

| File | Tests | Covers |
|---|---|---|
| `test_math_primitives.py` | 12 (+ parametrised: 33 items) | transform composition order, Euler XYZ convention, decompose/recompose, negative scale, gimbal lock, inverse, shear detection, look-at, Blender sensor-fit FOV, closed outward-wound primitives with correct volume, mesh blobs |
| `test_document_history.py` | 22 | serialisation round trip, stable ids across rename/duplicate, seeded ids, atomic invalid patches, parenting (keep transform, cycle prevention, shear refusal), delete re-parenting and reference cleanup, locks, collections, undo/redo of every command kind, revisions never decrease, gestures and cancel, merge window, history bounds, dirty tracking, modifier order/apply prerequisites, boolean prerequisites, transform spaces/pivots/snapping, camera tools, three-point lighting aim and ratio, keyframe move/delete/copy/paste/interpolation |
| `test_animation_procedural.py` | 9 (+ parametrised: 11 items) | hold/linear/extrapolation, easing curves, multi-turn Euler rotation, absolute (order-independent) evaluation, scene-dict evaluation, rational frame rates and wall-clock playback, reproducible procedural regeneration, rollback on failure, turntable and height-map terrain |
| `test_protocol_client.py` | 9 | envelope validation, marker framing, ack→result lifecycle with log noise, **stale-result rejection** (revision and project), typed failures, **worker crash → lost → restart**, bounded restart budget, cancellation, timeout and forced restart |
| `test_persistence.py` | 12 | **save/reopen consistency**, **atomic save under simulated crashes**, damaged-generation fallback, schema and newer-format rejection, JSON-only data, migration 1→2, **missing assets** and relinking, asset validation and dedupe, model-file checks (truncation, traversal, URLs, binary OBJ, size limits), autosave and **crash recovery**, clean-exit behaviour |
| `test_render_pipeline.py` | 12 | **output validation** (missing, empty, size, format, alpha, partials), ffprobe-verified MP4 at 24000/1001, explicit background for alpha and odd-size padding, refusal of incomplete sequences, render jobs that complete only after validation, success-without-output detected as failure, **cancellation cleanup** and resume of only missing frames, forced termination of a stuck worker, interrupted-job recovery |
| `test_sync.py` | 4 | geometry fingerprints, stale geometry rejection, undo reusing cached geometry, per-object engine failures |
| `test_gui.py` | 11 | window structure, actions/undo/redo, numeric entry, modal move = one undo step, Esc restore, axis constraint, locked objects, **viewport picking**, timeline keys and playback clock, workspace switching/reset, three-point lighting and camera from view, error reporting, every enabled menu action runs |
| `test_gl_viewport.py` | 1 | real OpenGL rendering: shaded geometry and selection outline present in the framebuffer |
| `test_engine_integration.py` | 10 | engine identity and script auto-execution disabled; **document conventions equal Blender's matrix_world** (parent chains, arbitrary Euler, animation, lens, 30000/1001 fps); modifier evaluation and invalid-geometry reports; Apply-failure preserves the document; preview stale rejection; 16-bit PNG and 32-bit EXR stills with alpha; missing-texture checker reported; **real render cancellation kills the process and cleans up**; real worker crash and restart; glTF/OBJ export → import round trip and bad-file rejection |

## Demonstration run

`scripts/run_demo.py` with Blender 4.5.17 LTS — see
`examples/arcadium/DEMO_REPORT.md` for the complete per-step record. Summary
of the run committed with this repository:

DEMO_SUMMARY_PLACEHOLDER

## Packaging

PyInstaller one-folder build (203 MB) launched under Xvfb; the frozen
application created its OpenGL viewport and started its scene and preview
workers from the bundled `worker_src` against Blender 4.5.17 LTS. See
`docs/PACKAGING.md`.

## Defects found by verification (and fixed)

Recorded because they show what the checks caught:

| Found by | Defect | Fix |
|---|---|---|
| GUI tests | Viewport event handlers were shadowed by Qt's defaults because the mixin came *after* the Qt class in the bases — picking, the gizmo and modal transforms did nothing | `class GLViewport(ViewportBase, QOpenGLWidget)` (and the software backend) |
| Screenshot review | OpenGL geometry did not draw: `ctypes.c_void_p` offsets were treated as client pointers | `QOpenGLShaderProgram.setAttributeBuffer` with byte offsets |
| Screenshot review | Numeric fields rendered blank: style sheets plus `NoButtons` spin boxes hide the text | keep button symbols, hide buttons via style sheet |
| Screenshot review | Property values clipped by page widths wider than the dock | grid button rows, compact combos, no horizontal scroll |
| Packaging run | Frozen app failed: `__main__.py` relative import | dedicated `packaging/launch.py` |
| Engine probe | EEVEE aborts the whole process without EGL (exit 134) | EEVEE is only used after a probe in a disposable worker |
| Demo run | Importer failures reported the trailing `Location:` line | report the exception line; full text in details |
| Client tests | An old worker's exit could clear the readiness of its replacement | exit handling bound to the specific process |
