"""Replaceable interactive viewport adapters.

``base.ViewportBase`` implements navigation, picking and manipulation; the
backends (``gl_viewport.GLViewport`` — OpenGL 3.3 core — and
``soft_viewport.SoftwareViewport`` — QPainter fallback) only draw.
"""
