# SPDX-License-Identifier: GPL-3.0-or-later
"""AUREOM CGI Blender worker.

Everything in this package runs *inside Blender's own Python interpreter*
(either ``blender --background --python worker_main.py`` or a dedicated
interpreter with the official ``bpy`` module). It must never be imported by the
GUI process. Because these modules call Blender's Python API they are licensed
GPL-3.0-or-later (see LICENSING.md).
"""
