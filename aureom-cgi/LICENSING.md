# Licensing notes

This is a summary of the obligations of the components AUREOM CGI uses, with
the official sources consulted. It is not legal advice; have distribution
terms reviewed before shipping a commercial product.

## Application code

The application code (GUI, document model, project format, tooling, tests)
has no licence chosen yet: the repository owner decides it. The constraints
below determine what is possible.

## Blender worker — GPL-3.0-or-later

The files in `src/aureom_cgi/engine/blender_worker/` call Blender's Python
API. Blender's licence page states that scripts using the Python API must be
shared under a GPL-compatible licence when published, and the FAQ describes
the route for separate programs: software that runs *outside* Blender, uses
no Blender code or API, and exchanges data with Blender may be licensed
freely. AUREOM CGI follows that structure:

* the worker package is marked `SPDX-License-Identifier: GPL-3.0-or-later`;
* the application communicates with it only through the documented JSON
  protocol over pipes (`docs/WORKER_PROTOCOL.md`) and never imports `bpy`.

Sources: <https://www.blender.org/about/license/>, <https://www.blender.org/support/faq/>.
The Blender Foundation contributor discussion at
<https://devtalk.blender.org/t/blender-gpl-licences-permissive-licenses/25273>
notes that the legal question is not settled; the Foundation follows the FSF
interpretation.

## Blender / bpy — GPL

Blender is not redistributed with the application; users install it (or the
`bpy` wheel, licensed GPL-3.0 per PyPI metadata) separately. If you choose to
bundle Blender, the GPL obligations for Blender apply to that distribution.

## Qt for Python (PySide6) — LGPL-3.0 / GPL / commercial

PySide6 is available under LGPLv3/GPLv3 or a Qt commercial licence. Using the
LGPL requires that users can replace the Qt libraries (keep them as separate
shared libraries — the PyInstaller one-folder layout does this — and provide
the licence texts and source offer). Qt's documentation tells commercial
licensees not to use the community `pip install pyside6` wheels.
Sources: <https://doc.qt.io/qtforpython-6/commercial/index.html>,
<https://doc.qt.io/qt-6/licensing.html>.

## FFmpeg — LGPL-2.1+ / GPL-2.0+

FFmpeg is LGPL-2.1-or-later, but builds that enable GPL components such as
libx264 are GPL as a whole. AUREOM CGI runs the user's `ffmpeg`/`ffprobe`
executables as separate programs and does not link or redistribute them.
H.264 is also subject to patent licensing in some jurisdictions.
Source: <https://www.ffmpeg.org/legal.html>.

## Other dependencies

* NumPy — BSD-3-Clause (and bundled permissive licences).
* jsonschema — MIT.
* pytest (tests only) — MIT. PyInstaller (packaging only) — GPL-2.0 with a
  bootloader exception that permits distributing the frozen application under
  any licence.

## Demo content

All Arcadium demo assets (studio HDR, logo texture, roughness map, height
map) are generated procedurally by `src/aureom_cgi/demo/assets.py` and are
released as CC0-1.0. "Arcadium" is used as the name of a fictional product.
