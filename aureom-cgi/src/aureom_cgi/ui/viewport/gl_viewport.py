"""OpenGL 3.3 core-profile interactive viewport.

Draws the document's derived geometry in real time from the current
navigation camera or through the active scene camera. This is an approximate
studio preview shading (three fixed lights, Blinn–Phong with a roughness-
mapped exponent, sRGB output) — not the engine's renderer; the "Rendered
Preview" tab shows actual Blender output.
"""
from __future__ import annotations

import time

import numpy as np
from PySide6.QtGui import QColor, QOpenGLContext, QPainter, QSurfaceFormat
from PySide6.QtOpenGL import (QOpenGLBuffer, QOpenGLFramebufferObject, QOpenGLShader, QOpenGLShaderProgram,
                              QOpenGLVertexArrayObject)
from PySide6.QtOpenGLWidgets import QOpenGLWidget

from ..theme import C
from .base import ViewportBase
from .overlay import grid_segments, line_shapes, paint_overlay

GL_COLOR_BUFFER_BIT, GL_DEPTH_BUFFER_BIT = 0x4000, 0x0100
GL_DEPTH_TEST, GL_BLEND, GL_CULL_FACE, GL_MULTISAMPLE = 0x0B71, 0x0BE2, 0x0B44, 0x809D
GL_TRIANGLES, GL_LINES, GL_FLOAT = 0x0004, 0x0001, 0x1406
GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA = 0x0302, 0x0303
GL_TEXTURE_2D, GL_TEXTURE0, GL_FRAMEBUFFER, GL_LEQUAL, GL_LESS = 0x0DE1, 0x84C0, 0x8D40, 0x0203, 0x0201
GL_VERSION, GL_RENDERER = 0x1F02, 0x1F01

MESH_VS = """#version 330 core
layout(location=0) in vec3 a_pos; layout(location=1) in vec3 a_nrm;
uniform mat4 u_model; uniform mat4 u_viewproj; uniform mat3 u_nmat;
out vec3 v_n; out vec3 v_w;
void main(){ vec4 w = u_model*vec4(a_pos,1.0); v_w = w.xyz; v_n = u_nmat*a_nrm; gl_Position = u_viewproj*w; }"""

MESH_FS = """#version 330 core
in vec3 v_n; in vec3 v_w;
uniform vec3 u_eye; uniform vec3 u_color; uniform float u_metal; uniform float u_rough; uniform vec3 u_emit;
uniform float u_alpha; uniform float u_missing; uniform float u_pending; uniform float u_mask; uniform int u_mode;
out vec4 frag;
vec3 to_srgb(vec3 c){ c=max(c,0.0); return mix(c*12.92, 1.055*pow(c, vec3(1.0/2.4))-0.055, step(0.0031308,c)); }
void main(){
  if(u_mode==1){ frag = vec4(u_mask,0.0,0.0,1.0); return; }
  vec3 n = normalize(v_n); vec3 v = normalize(u_eye - v_w); if(dot(n,v)<0.0) n=-n;
  vec3 base = u_color;
  if(u_missing>0.5){ float ch = mod(floor(v_w.x*25.0)+floor(v_w.y*25.0)+floor(v_w.z*25.0),2.0); base = mix(vec3(0.0), vec3(1.0,0.0,1.0), ch); }
  vec3 L1 = normalize(vec3(0.55,-0.6,0.75)); vec3 L2 = normalize(vec3(-0.75,-0.35,0.35)); vec3 L3 = normalize(vec3(-0.2,0.85,0.55));
  float hemi = 0.5+0.5*n.z;
  vec3 diff = base*(1.0-u_metal);
  vec3 amb = mix(vec3(0.035,0.036,0.04), vec3(0.16,0.16,0.175), hemi);
  vec3 col = diff*(amb + 0.95*max(dot(n,L1),0.0)*vec3(1.0,0.96,0.9) + 0.32*max(dot(n,L2),0.0)*vec3(0.85,0.9,1.0)
                   + 0.38*max(dot(n,L3),0.0));
  float shin = mix(300.0, 6.0, clamp(u_rough,0.0,1.0)); vec3 F0 = mix(vec3(0.04), base, u_metal);
  float s = pow(max(dot(n,normalize(L1+v)),0.0), shin) + 0.35*pow(max(dot(n,normalize(L2+v)),0.0), shin)
          + 0.5*pow(max(dot(n,normalize(L3+v)),0.0), shin);
  float fres = pow(1.0-max(dot(n,v),0.0),5.0);
  vec3 F = F0 + (1.0-F0)*fres*(1.0-u_rough);
  col += F * s * (shin+8.0)/90.0;
  vec3 r = reflect(-v,n);
  col += F * mix(vec3(0.05), vec3(0.28,0.28,0.3), smoothstep(-0.2,0.6,r.z)) * (1.0-0.75*u_rough);
  col += u_emit;
  if(u_pending>0.5){ float st = step(0.5, fract((gl_FragCoord.x+gl_FragCoord.y)/14.0)); col = mix(col, col*0.75+vec3(0.06,0.05,0.04), st*0.5); }
  frag = vec4(to_srgb(col), u_alpha);
}"""

LINE_VS = """#version 330 core
layout(location=0) in vec3 a_pos; layout(location=1) in vec3 a_col;
uniform mat4 u_viewproj; out vec3 v_col;
void main(){ v_col = a_col; gl_Position = u_viewproj*vec4(a_pos,1.0); }"""
LINE_FS = """#version 330 core
in vec3 v_col; uniform float u_alpha; out vec4 frag; void main(){ frag = vec4(v_col, u_alpha); }"""

OUTLINE_VS = """#version 330 core
out vec2 v_uv;
void main(){ vec2 p = vec2((gl_VertexID<<1)&2, gl_VertexID&2); v_uv = p; gl_Position = vec4(p*2.0-1.0, 0.0, 1.0); }"""
OUTLINE_FS = """#version 330 core
in vec2 v_uv; uniform sampler2D u_mask; uniform vec2 u_texel; uniform vec3 u_c1; uniform vec3 u_c2; out vec4 frag;
void main(){
  float m0 = texture(u_mask, v_uv).r;
  float mx = 0.0;
  for(int dx=-2; dx<=2; ++dx) for(int dy=-2; dy<=2; ++dy){ mx = max(mx, texture(u_mask, v_uv+vec2(dx,dy)*u_texel).r); }
  if(mx <= 0.0 || m0 >= mx) discard;
  frag = vec4(mx > 0.75 ? u_c2 : u_c1, 1.0);
}"""


def _rgb(hex_color: str):
    c = QColor(hex_color)
    return (c.redF(), c.greenF(), c.blueF())


class GLViewport(ViewportBase, QOpenGLWidget):
    backend_name = "OpenGL"

    def __init__(self, session, host, parent=None):
        super().__init__(parent)
        self._vp_init(session, host)
        self._gpu: dict[int, tuple] = {}
        self._gpu_used: dict[int, float] = {}
        self.gl_info = "OpenGL (initialising)"
        self.failed = None

    @staticmethod
    def default_format() -> QSurfaceFormat:
        fmt = QSurfaceFormat()
        fmt.setVersion(3, 3)
        fmt.setProfile(QSurfaceFormat.CoreProfile)
        fmt.setDepthBufferSize(24)
        fmt.setStencilBufferSize(8)
        fmt.setSamples(4)
        return fmt

    # ------------------------------------------------------------ GL setup
    def _program(self, vs, fs):
        prog = QOpenGLShaderProgram(self)
        if not prog.addShaderFromSourceCode(QOpenGLShader.Vertex, vs) or \
                not prog.addShaderFromSourceCode(QOpenGLShader.Fragment, fs) or not prog.link():
            raise RuntimeError(f"shader build failed: {prog.log()}")
        return prog

    def initializeGL(self):
        self.f = QOpenGLContext.currentContext().functions()
        try:
            self.mesh_prog = self._program(MESH_VS, MESH_FS)
            self.line_prog = self._program(LINE_VS, LINE_FS)
            self.outline_prog = self._program(OUTLINE_VS, OUTLINE_FS)
        except RuntimeError as e:
            self.failed = str(e)
            return
        self.line_vao = QOpenGLVertexArrayObject(self)
        self.line_vao.create()
        self.line_buf = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        self.line_buf.create()
        self.line_buf.setUsagePattern(QOpenGLBuffer.DynamicDraw)
        self.empty_vao = QOpenGLVertexArrayObject(self)
        self.empty_vao.create()
        self.mask_fbo = None
        ver = self.f.glGetString(GL_VERSION) or ""
        ren = self.f.glGetString(GL_RENDERER) or ""
        self.gl_info = f"OpenGL {ver.split(' ')[0]} · {ren.split('(')[0].strip()}"

    def _mesh_buffers(self, dm):
        key = id(dm)
        if key in self._gpu:
            self._gpu_used[key] = time.monotonic()
            return self._gpu[key]
        data = np.ascontiguousarray(np.hstack([dm.positions, dm.normals]).astype(np.float32))
        vao = QOpenGLVertexArrayObject(self)
        vao.create()
        vao.bind()
        buf = QOpenGLBuffer(QOpenGLBuffer.VertexBuffer)
        buf.create()
        buf.bind()
        buf.allocate(data.tobytes(), data.nbytes)
        prog = self.mesh_prog
        prog.enableAttributeArray(0)
        prog.setAttributeBuffer(0, GL_FLOAT, 0, 3, 24)
        prog.enableAttributeArray(1)
        prog.setAttributeBuffer(1, GL_FLOAT, 12, 3, 24)
        vao.release()
        buf.release()
        entry = (vao, buf, len(dm.positions), dm)
        self._gpu[key] = entry
        self._gpu_used[key] = time.monotonic()
        return entry

    def _gc_buffers(self):
        now = time.monotonic()
        for key in [k for k, t in self._gpu_used.items() if now - t > 5.0]:
            vao, buf, _, _ = self._gpu.pop(key)
            self._gpu_used.pop(key, None)
            buf.destroy()
            vao.destroy()

    # ------------------------------------------------------------ painting
    def paintGL(self):
        self.tick_fps()
        f = self.f
        f.glClearColor(0.105, 0.11, 0.122, 1.0)
        f.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        if self.failed:
            p = QPainter(self)
            p.setPen(QColor(C["error"]))
            p.drawText(20, 30, f"OpenGL viewport unavailable: {self.failed}")
            p.end()
            return
        self.rebuild()
        dpr = self.devicePixelRatioF()
        W, H = int(self.width() * dpr), int(self.height() * dpr)
        view, proj, frame = self.matrices()
        vp = (proj @ view).astype(np.float32)
        eye = np.linalg.inv(view)[:3, 3]
        f.glEnable(GL_DEPTH_TEST)
        f.glDepthFunc(GL_LEQUAL)
        f.glEnable(GL_MULTISAMPLE)
        # ---- grid & glyph lines
        segs, _ = grid_segments(self.cam.distance)
        render_aspect = self.session.doc.render["resolution_x"] / self.session.doc.render["resolution_y"]
        segs = segs + line_shapes(self.items, render_aspect)
        self._draw_lines(segs, vp, alpha=1.0)
        # ---- meshes (opaque first, then transparent)
        prog = self.mesh_prog
        prog.bind()
        prog.setUniformValue1i(prog.uniformLocation("u_mode"), 0)
        self._set_mat4(prog, "u_viewproj", vp)
        prog.setUniformValue(prog.uniformLocation("u_eye"), *[float(x) for x in eye])
        meshes = [it for it in self.items if it.kind == "mesh" and it.mesh is not None and len(it.mesh.positions)
                  and not it.wire_only]
        f.glDisable(GL_BLEND)
        for it in sorted(meshes, key=lambda i: i.alpha < 1.0):
            if it.alpha < 1.0:
                f.glEnable(GL_BLEND)
                f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
            self._draw_mesh(prog, it)
        f.glDisable(GL_BLEND)
        prog.release()
        # ---- selection outline
        sel = [it for it in meshes if it.selected]
        if sel:
            self._draw_outline(sel, vp, W, H)
        # ---- gizmo (on top)
        g = self.gizmo_axes_screen(view, proj) if not self.camera_view else None
        if g is not None:
            c, L, axes = g
            gsegs = []
            for name in axes:
                d = np.zeros(3)
                d["xyz".index(name)] = 1.0
                col = C[f"axis_{name}"] if self._hover_axis != name else "#ffffff"
                tip = c + d * L
                gsegs.append((c, tip, col))
                side = np.cross(d, [0, 0, 1.0] if name != "z" else [1.0, 0, 0])
                side = side / np.linalg.norm(side) * 0.06 * L
                gsegs.append((tip, tip - d * 0.16 * L + side, col))
                gsegs.append((tip, tip - d * 0.16 * L - side, col))
            f.glDisable(GL_DEPTH_TEST)
            self._draw_lines(gsegs, vp, alpha=1.0)
            f.glEnable(GL_DEPTH_TEST)
        self._gc_buffers()
        # ---- 2D overlays
        f.glDisable(GL_DEPTH_TEST)
        p = QPainter(self)
        lines = [self.gl_info + " · interactive"]
        pending = [it.name for it in self.items if it.status == "evaluating"]
        errs = [it.name for it in self.items if it.status == "error"]
        if pending:
            lines.append(f"Evaluating modifiers in engine: {', '.join(pending[:3])}{'…' if len(pending) > 3 else ''} (showing base mesh)")
        if errs:
            lines.append(f"Engine evaluation failed: {', '.join(errs[:3])}")
        if any(it.missing_texture for it in self.items):
            lines.append("Missing textures shown as magenta/black checker")
        paint_overlay(self, p, view, proj, frame, self.items, lines)
        p.end()

    def _set_mat4(self, prog, name, m):
        from PySide6.QtGui import QMatrix4x4
        prog.setUniformValue(prog.uniformLocation(name), QMatrix4x4(*[float(v) for v in np.asarray(m).reshape(-1)]))

    def _set_mat3(self, prog, name, m):
        from PySide6.QtGui import QMatrix3x3
        prog.setUniformValue(prog.uniformLocation(name), QMatrix3x3([float(v) for v in np.asarray(m).reshape(-1)]))

    def _draw_mesh(self, prog, it, mask: float | None = None):
        vao, buf, count, _ = self._mesh_buffers(it.mesh)
        model = it.world.astype(np.float32)
        self._set_mat4(prog, "u_model", model)
        try:
            nmat = np.linalg.inv(model[:3, :3]).T
        except np.linalg.LinAlgError:
            nmat = np.eye(3)
        self._set_mat3(prog, "u_nmat", nmat)
        if mask is None:
            prog.setUniformValue(prog.uniformLocation("u_color"), *[float(c) for c in it.color])
            prog.setUniformValue1f(prog.uniformLocation("u_metal"), float(it.metallic))
            prog.setUniformValue1f(prog.uniformLocation("u_rough"), float(it.roughness))
            prog.setUniformValue(prog.uniformLocation("u_emit"), *[float(c) for c in it.emission])
            prog.setUniformValue1f(prog.uniformLocation("u_alpha"), float(it.alpha))
            prog.setUniformValue1f(prog.uniformLocation("u_missing"), 1.0 if it.missing_texture else 0.0)
            prog.setUniformValue1f(prog.uniformLocation("u_pending"), 1.0 if it.status == "evaluating" else 0.0)
        else:
            prog.setUniformValue1f(prog.uniformLocation("u_mask"), mask)
        vao.bind()
        self.f.glDrawArrays(GL_TRIANGLES, 0, count)
        vao.release()

    def _draw_lines(self, segs, vp, alpha=1.0):
        if not segs:
            return
        data = np.empty((len(segs) * 2, 6), np.float32)
        for i, (a, b, col) in enumerate(segs):
            rgb = _rgb(col)          # line colours are display colours (no conversion)
            data[2 * i, :3], data[2 * i, 3:] = a, rgb
            data[2 * i + 1, :3], data[2 * i + 1, 3:] = b, rgb
        prog = self.line_prog
        prog.bind()
        self._set_mat4(prog, "u_viewproj", vp)
        prog.setUniformValue1f(prog.uniformLocation("u_alpha"), alpha)
        self.line_vao.bind()
        self.line_buf.bind()
        self.line_buf.allocate(data.tobytes(), data.nbytes)
        prog.enableAttributeArray(0)
        prog.setAttributeBuffer(0, GL_FLOAT, 0, 3, 24)
        prog.enableAttributeArray(1)
        prog.setAttributeBuffer(1, GL_FLOAT, 12, 3, 24)
        self.f.glDrawArrays(GL_LINES, 0, len(data))
        self.line_buf.release()
        self.line_vao.release()
        prog.release()

    def _draw_outline(self, sel, vp, W, H):
        if self.mask_fbo is None or self.mask_fbo.size().width() != W or self.mask_fbo.size().height() != H:
            self.mask_fbo = QOpenGLFramebufferObject(W, H, QOpenGLFramebufferObject.Attachment.Depth)
        self.mask_fbo.bind()
        self.f.glViewport(0, 0, W, H)
        self.f.glClearColor(0, 0, 0, 0)
        self.f.glClear(GL_COLOR_BUFFER_BIT | GL_DEPTH_BUFFER_BIT)
        prog = self.mesh_prog
        prog.bind()
        prog.setUniformValue1i(prog.uniformLocation("u_mode"), 1)
        self._set_mat4(prog, "u_viewproj", vp)
        for it in sel:
            self._draw_mesh(prog, it, mask=1.0 if it.active else 0.5)
        prog.setUniformValue1i(prog.uniformLocation("u_mode"), 0)
        prog.release()
        self.mask_fbo.release()
        self.f.glBindFramebuffer(GL_FRAMEBUFFER, self.defaultFramebufferObject())
        self.f.glViewport(0, 0, W, H)
        self.f.glDisable(GL_DEPTH_TEST)
        self.f.glEnable(GL_BLEND)
        self.f.glBlendFunc(GL_SRC_ALPHA, GL_ONE_MINUS_SRC_ALPHA)
        op = self.outline_prog
        op.bind()
        self.f.glActiveTexture(GL_TEXTURE0)
        self.f.glBindTexture(GL_TEXTURE_2D, self.mask_fbo.texture())
        op.setUniformValue1i(op.uniformLocation("u_mask"), 0)
        op.setUniformValue(op.uniformLocation("u_texel"), 1.0 / W, 1.0 / H)
        op.setUniformValue(op.uniformLocation("u_c1"), *_rgb(C["cobalt"]))
        op.setUniformValue(op.uniformLocation("u_c2"), *_rgb(C["cobalt_hi"]))
        self.empty_vao.bind()
        self.f.glDrawArrays(GL_TRIANGLES, 0, 3)
        self.empty_vao.release()
        op.release()
        self.f.glDisable(GL_BLEND)
        self.f.glEnable(GL_DEPTH_TEST)
