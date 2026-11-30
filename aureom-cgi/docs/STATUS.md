# Capability status

Legend — **Implemented**: code exists and is reachable. **Integrated**: wired
end-to-end through the desktop interface and/or the session API with the real
Blender engine. **Tested**: covered by automated tests (`tests/`) and/or the
verified demonstration (`scripts/run_demo.py`). Engine tests ran against
Blender 4.5.17 LTS and 5.2.5 LTS (bpy) on Linux; see `docs/VERIFICATION.md`.

| Area | Capability | Impl. | Integr. | Tested | Notes |
|---|---|:-:|:-:|:-:|---|
| Shell | Menus, workspace tabs (Layout · Model · Materials · Lighting · Animate · Render), save status, engine status, render controls | ✓ | ✓ | ✓ | `test_gui.py` |
| Shell | Resizable docks, per-workspace layouts, workspace reset, keyboard shortcuts, high-DPI (pass-through scaling, SVG icons at device ratio) | ✓ | ✓ | ✓ | high-DPI verified at ratio 1 only |
| Document | Stable ids, revisions, selection, visibility, render visibility, locking, parenting (cycle-safe, keep-transform with shear check), duplication, deletion, rename, collections | ✓ | ✓ | ✓ | |
| Transforms | Primitives (cube with per-axis size, plane, sphere, cylinder, cone, torus); numeric entry (local/world), reset, pivots, snapping, gesture grouping | ✓ | ✓ | ✓ | |
| Transforms | Viewport manipulation: translate arrows; modal G/R/S with X/Y/Z constraint, snapping, Esc cancel | ✓ | ✓ | ✓ | rotate/scale have no on-screen handles (modal keys + numeric) |
| Modelling | Duplicate, bevel, subdivision, solidify, boolean, flat/smooth/auto shading, ordering, enable/viewport toggles, apply (engine-evaluated), remove | ✓ | ✓ | ✓ | |
| Modelling | Prerequisite validation and invalid-geometry reports (naming the modifier) | ✓ | ✓ | ✓ | |
| Modelling | Vertex/edge/face selection and topology editing | – | – | – | **Deferred** (separate milestone, as specified) |
| Materials | PBR base colour, metallic, roughness, transmission, IOR, coat, emission, alpha, normal map; colour vs data texture slots; UV scale/offset/rotation; six original presets (+ emissive, studio floor) | ✓ | ✓ | ✓ | viewport shows base colours, not textures |
| Materials | Missing textures: detection, MISSING labels, magenta/black checker in viewport and renders, relink | ✓ | ✓ | ✓ | demo step 4/8 |
| Lighting | Point, spot, area, sun (Blender units, labelled), shadows toggle, environment image with licence note, three-point preset | ✓ | ✓ | ✓ | |
| Cameras | Perspective/orthographic, focal length, sensor size/fit, FOV readout, clipping, shift, DOF (focus object/distance, f-stop), framing guides, look at, align to view, reset, saved viewpoints, explicit render camera | ✓ | ✓ | ✓ | |
| Animation | Keys for transforms, camera focal/focus, light power/colour/cone, material colours/strength/roughness/metallic, world strength | ✓ | ✓ | ✓ | |
| Animation | Hold/linear/ease interpolation, copy/paste, move/delete, range, looping, stepping, scrubbing, rational fps, absolute evaluation, wall-clock playback | ✓ | ✓ | ✓ | no curve (graph) editor; no motion blur (integer frames) |
| Rendering | Fast preview (Cycles low-spp + OIDN; EEVEE after probe; Workbench) and final (Cycles/EEVEE) | ✓ | ✓ | ✓ | EEVEE final renders not exercised on a GPU here |
| Rendering | Resolution, frame range, frame rate, sampling, denoising, transparency, output dir, formats, progress, cancellation, errors, immutable snapshots, separate processes, output validation, missing-frame reports, resume, interruption recovery | ✓ | ✓ | ✓ | |
| Export | PNG stills/sequences (8/16-bit, alpha), OpenEXR (half/float, alpha), MP4 (libx264 → fallbacks) verified with ffprobe, explicit background for alpha | ✓ | ✓ | ✓ | |
| Assets | glTF/GLB/OBJ import with pre-validation (size, structure, traversal/URL refusal), diagnostics (units, orientation, ignored features), copying, relinking; PNG/JPEG textures; HDR/EXR/PNG/JPEG environments | ✓ | ✓ | ✓ | |
| Assets | Export of selected objects to GLB/glTF/OBJ with "not preserved" notes | ✓ | ✓ | ✓ | material/light animation not exported |
| Project | `.aureomcgi` bundles, atomic generational saves, checksums, schema validation, migration (format 1→2), autosave, crash recovery, missing-asset reporting, thumbnails, optional `.blend` snapshot | ✓ | ✓ | ✓ | |
| Undo | All listed command kinds, gesture grouping, cancel, merge window, bounds (256 commands / 64 MiB) | ✓ | ✓ | ✓ | |
| Engine | Typed versioned protocol, ack/result/failure, stale rejection, crash detection and bounded restart, timeouts, cooperative + enforced cancellation | ✓ | ✓ | ✓ | |
| Viewport | OpenGL 3.3 core interactive viewport (shaded, selection outline, glyphs, gizmo, camera view with guides); QPainter fallback | ✓ | ✓ | ✓ | GL pixel test under Xvfb/llvmpipe |
| Procedural | Linear array, circular array, façade, turntable, height-map terrain; seeds and parameters stored; reproducible regeneration | ✓ | ✓ | ✓ | |
| Packaging | PyInstaller one-folder spec, frozen worker path, setup script for managed bpy engines | ✓ | ✓ | Linux | frozen build launched and connected to Blender 4.5 (see `docs/PACKAGING.md`) |

## Known limitations

* Linux only was tested. Windows/macOS code paths (process flags, paths,
  `pid_alive`) are written but unverified.
* Cycles ran on CPU here; GPU device selection is passed through (`AUREOM_CYCLES_DEVICE`) but untested.
* The interactive viewport's shading is an approximation for modelling and
  layout; look development uses the Rendered preview.
* Box selection in the viewport is not implemented (click, Shift-click and the
  outliner's multi-select are).
* Imported multi-material meshes keep their material slots; there is no
  per-face material assignment UI.
