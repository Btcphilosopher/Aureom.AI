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
of the run committed with this repository (outputs in `examples/arcadium/`):

Result: **all steps passed** in 1174.2 s (4 CPU cores, CPU Cycles).

| Step | Time | Key verified facts |
|---|---|---|
| 1. Create the project | 0.74 s | project bundle created at Arcadium.aureomcgi (generation 1) |
| 2. Add and transform primitives | 0.0 s | primitive types used: cube, cylinder, plane, torus |
| 3. Apply bevel and other supported modifiers | 0.25 s | foot bevel applied in the engine and baked into mesh data (256 vertices, 226 faces); 3 duplicates placed; boolean recess adds geometry: bevel only 152 vertices → bevel + boolean 160 vertices; invalid boolean reported by the engine: “Body: 'Boolean' produced an empty mesh (intersect with the operand removed all geometry). The render will show nothing for this o; undo restored the valid boolean |
| 4. Assign materials (and the missing-texture case) | 0.01 s | missing texture detected: assets/textures/arcadium_logo.png (used by material 'Logo Decal' base_color); the file was moved away to simulate a broken link |
| 5. Configure lighting | 0.0 s | three-point preset created real key, fill and rim lights |
| 6. Position the camera | 0.0 s | render camera: Hero Camera, 50.0 mm, DOF f/5.6 focused on the console |
| 7. Add animation keyframes | 0.0 s | turntable rotation Z: f1=0.0°, f13=90.0°, f25=180.0°, f37=270.0°, f48=352.5°; evaluation at absolute frames is identical when scrubbed in random and reverse order |
| 8. Preview selected frames (fast preview mode) | 28.75 s | first preview: the engine substituted the magenta/black checker and reported it — material 'Logo Decal' base_color: texture 'arcadium_logo' not found at Arcadium.aureomcg; relinked the logo to assets/textures/relink_source_logo.png; no missing assets remain; a preview requested at revision 113 finished after an edit (now 114) and was rejected as stale, not displayed |
| 9. Save and reopen | 1.46 s | preview thumbnail stored in the project; reopened document is identical (generation 2, revision 114, 30 objects, 3 tracks, 1 mesh blobs) |
| 10. Render a still (final quality) | 103.57 s | still_0001.png: PNG 1280×720, 8-bit, cycles 96 spp + OIDN, rendered from immutable snapshot rev 114 |
| 11. Render an animation sequence (cancel, then resume) | 1033.5 s | cancelled after 3 validated frames; worker stopped; no .partial files left; resumed run rendered only the missing frames; all 48 frame(s) rendered and validated (965 s, run 2) |
| 12. Assemble a playable video | 1.06 s | ffprobe: h264 960×540 yuv420p, 48 frames, 24/1 fps, 2.000 s, mov,mp4,m4a,3gp,3g2,mj2 |
| A. Export, and a failed import | 1.41 s | truncated.glb: rejected before the engine — GLB header declares 212724 bytes but the file has 106362 (truncated or corrupt); escape.gltf: rejected before the engine — external reference '../../../etc/passwd' escapes the model folder; broken_accessor.glb: engine importer failed — the GLB importer rejected the file: TypeError: 'NoneType' object is not subscriptable; round-trip import of the exported GLB into a scratch project: 22 objects, 8 materials; glTF +Y up converted to +Z up |
| B. Engine worker crash and automatic restart | 1.34 s | in-flight request ended as 'lost': engine worker exited unexpectedly (exit code -6); worker restarted (pid 15304 → 15323) and answers: Blender 4.5.17 LTS |
| C. Recovery after an application crash | 0.87 s | child application process killed abruptly (exit -9); on restart, recovery found: 'Arcadium Product Film' (Arcadium.aureomcgi) — autosaved 2026-11-30T09:44:30+00:00 at revision 117; last explicit save 2026-11-30T09:44:29+00:; recovered edits present (console z=0.05, camera 'Hero Camera (edited before crash)'); marked unsaved: True |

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
