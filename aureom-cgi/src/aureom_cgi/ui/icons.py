"""Original line icons (24×24 SVG), rendered crisply at the device pixel ratio."""
from __future__ import annotations

from functools import lru_cache

from PySide6.QtCore import QByteArray, QRectF, QSize, Qt
from PySide6.QtGui import QGuiApplication, QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

from .theme import C

_P = {
    "cube": '<path d="M12 3 20 7.5v9L12 21 4 16.5v-9z"/><path d="M4 7.5 12 12l8-4.5M12 12v9"/>',
    "plane": '<path d="M3 15 9 9h12l-6 6z"/>',
    "sphere": '<circle cx="12" cy="12" r="8.5"/><ellipse cx="12" cy="12" rx="8.5" ry="3.2"/><path d="M12 3.5c-2.5 2.3-3.5 5.1-3.5 8.5s1 6.2 3.5 8.5" opacity=".55"/>',
    "cylinder": '<ellipse cx="12" cy="6" rx="7" ry="2.6"/><path d="M5 6v12c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6V6"/>',
    "cone": '<path d="M12 3 5 18M12 3l7 15"/><ellipse cx="12" cy="18" rx="7" ry="2.6"/>',
    "torus": '<ellipse cx="12" cy="12" rx="9" ry="5.5"/><ellipse cx="12" cy="11.2" rx="3.6" ry="1.6"/>',
    "empty": '<path d="M12 4v16M4 12h16M7 7l10 10M17 7 7 17" opacity=".8"/>',
    "collection": '<path d="M3 7h7l2 2h9v10H3z"/>',
    "light_point": '<circle cx="12" cy="11" r="4.5"/><path d="M12 2.5v2M12 17.5v2M3.5 11h2M18.5 11h2M6 5l1.4 1.4M16.6 15.6 18 17M6 17l1.4-1.4M16.6 6.4 18 5"/>',
    "light_spot": '<path d="M9 4h6l1.5 4h-9z"/><path d="M7.5 8 4 20M16.5 8 20 20" opacity=".8"/><path d="M4 20h16" stroke-dasharray="2 2"/>',
    "light_area": '<rect x="5" y="4" width="14" height="7" rx="1"/><path d="M7 14l-2 5M12 14v5M17 14l2 5" opacity=".8"/>',
    "light_sun": '<circle cx="12" cy="12" r="3.5"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9 7 7M17 17l2.1 2.1M4.9 19.1 7 17M17 7l2.1-2.1"/>',
    "camera": '<rect x="3" y="7" width="13" height="10" rx="1.5"/><path d="M16 10.5 21 8v8l-5-2.5"/>',
    "world": '<circle cx="12" cy="12" r="8.5"/><path d="M3.5 12h17M12 3.5c3 3 3 14 0 17M12 3.5c-3 3-3 14 0 17"/>',
    "eye": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="3"/>',
    "eye_off": '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z" opacity=".35"/><path d="M4 20 20 4"/>',
    "render_on": '<rect x="4" y="5" width="16" height="12" rx="1.5"/><path d="M9 21h6M12 17v4"/>',
    "render_off": '<rect x="4" y="5" width="16" height="12" rx="1.5" opacity=".35"/><path d="M4 20 20 4"/>',
    "lock": '<rect x="5" y="11" width="14" height="9" rx="1.5"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>',
    "unlock": '<rect x="5" y="11" width="14" height="9" rx="1.5" opacity=".55"/><path d="M8 11V8a4 4 0 0 1 7.6-1.7" opacity=".55"/>',
    "play": '<path d="M8 5v14l11-7z" fill="currentColor"/>',
    "pause": '<path d="M8 5h3v14H8zM13 5h3v14h-3z" fill="currentColor"/>',
    "step_fwd": '<path d="M6 6v12l8-6z" fill="currentColor"/><path d="M17 6v12"/>',
    "step_back": '<path d="M18 6v12l-8-6z" fill="currentColor"/><path d="M7 6v12"/>',
    "jump_start": '<path d="M5 5v14M19 6v12l-9-6z"/>',
    "jump_end": '<path d="M19 5v14M5 6v12l9-6z"/>',
    "key": '<path d="M12 4 20 12 12 20 4 12z" fill="currentColor" opacity=".9"/>',
    "key_prev": '<path d="M14 6 8 12l6 6z" fill="currentColor"/><path d="M18 9l3 3-3 3-3-3z"/>',
    "key_next": '<path d="M10 6l6 6-6 6z" fill="currentColor"/><path d="M6 9l3 3-3 3-3-3z"/>',
    "loop": '<path d="M4 12a6 6 0 0 1 6-6h8l-3-3M20 12a6 6 0 0 1-6 6H6l3 3"/>',
    "render_still": '<rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="12" cy="12" r="3.5"/>',
    "render_anim": '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M3 9h18M3 15h18M7 5v4M12 5v4M17 5v4M7 15v4M12 15v4M17 15v4"/>',
    "preview": '<rect x="3" y="4" width="18" height="13" rx="1.5"/><path d="M10 8.5v5l4.5-2.5z" fill="currentColor"/><path d="M8 21h8"/>',
    "cancel": '<circle cx="12" cy="12" r="8.5"/><path d="M8.5 8.5l7 7M15.5 8.5l-7 7"/>',
    "save": '<path d="M5 3h11l3 3v15H5z"/><path d="M8 3v6h8V3M8 21v-7h8v7"/>',
    "undo": '<path d="M9 14 4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
    "redo": '<path d="M15 14l5-5-5-5"/><path d="M20 9H10a6 6 0 0 0 0 12h3"/>',
    "duplicate": '<rect x="8" y="8" width="12" height="12" rx="1.5"/><path d="M16 8V5.5A1.5 1.5 0 0 0 14.5 4h-9A1.5 1.5 0 0 0 4 5.5v9A1.5 1.5 0 0 0 5.5 16H8"/>',
    "delete": '<path d="M4 7h16M10 7V4h4v3M6 7l1 13h10l1-13"/>',
    "bevel": '<path d="M4 20V9l5-5h11"/><path d="M4 9h5V4" opacity=".55"/>',
    "subdivision": '<rect x="4" y="4" width="16" height="16" rx="5"/><path d="M12 4v16M4 12h16" opacity=".55"/>',
    "solidify": '<path d="M3 9h18M3 15h18"/><path d="M3 9v6M21 9v6" opacity=".55"/>',
    "boolean": '<circle cx="9.5" cy="12" r="5.5"/><circle cx="14.5" cy="12" r="5.5" stroke-dasharray="2 1.6"/>',
    "material": '<circle cx="12" cy="12" r="8.5"/><path d="M6.5 9a6 6 0 0 1 5-3.5" opacity=".7"/><circle cx="9" cy="9" r="1.2" fill="currentColor"/>',
    "texture": '<rect x="4" y="4" width="16" height="16" rx="1.5"/><path d="M4 16l5-5 4 4 3-3 4 4"/><circle cx="15.5" cy="8.5" r="1.5"/>',
    "folder": '<path d="M3 6h6l2 2h10v11H3z"/>',
    "video": '<rect x="3" y="6" width="13" height="12" rx="1.5"/><path d="M16 10l5-3v10l-5-3z"/>',
    "warning": '<path d="M12 3 22 20H2z"/><path d="M12 9v5M12 16.5v.5"/>',
    "import": '<path d="M12 3v12M7 10l5 5 5-5"/><path d="M4 17v3h16v-3"/>',
    "export": '<path d="M12 15V3M7 8l5-5 5 5"/><path d="M4 17v3h16v-3"/>',
    "look_at": '<circle cx="12" cy="12" r="3"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/>',
    "reset": '<path d="M4 12a8 8 0 1 0 2.3-5.6"/><path d="M4 4v4h4"/>',
    "procedural": '<path d="M4 6h4v4H4zM10 6h4v4h-4zM16 6h4v4h-4zM4 14h4v4H4zM10 14h4v4h-4z"/><path d="M16 16h4" opacity=".55"/>',
    "frame": '<path d="M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5"/>',
    "check": '<path d="M5 12.5l4.5 4.5L19 7.5"/>',
    "engine": '<circle cx="12" cy="12" r="3"/><path d="M12 2.5v3M12 18.5v3M2.5 12h3M18.5 12h3M5.3 5.3l2.1 2.1M16.6 16.6l2.1 2.1M5.3 18.7l2.1-2.1M16.6 7.4l2.1-2.1"/>',
    "up": '<path d="M6 15l6-6 6 6"/>',
    "down": '<path d="M6 9l6 6 6-6"/>',
    "apply": '<path d="M4 12.5l5 5L20 6.5"/><path d="M4 21h16" opacity=".55"/>',
    "keyframe_add": '<path d="M11 4 18 11 11 18 4 11z" fill="currentColor" opacity=".9"/><path d="M19 15v6M16 18h6"/>',
}


def svg(name: str, color: str) -> bytes:
    body = _P[name].replace("currentColor", color)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" stroke="{color}" '
            f'stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round">{body}</svg>').encode()


@lru_cache(maxsize=512)
def pixmap(name: str, size: int = 18, color: str | None = None, dpr: float | None = None) -> QPixmap:
    dpr = dpr or (QGuiApplication.primaryScreen().devicePixelRatio() if QGuiApplication.primaryScreen() else 1.0)
    pm = QPixmap(int(size * dpr), int(size * dpr))
    pm.fill(Qt.transparent)
    r = QSvgRenderer(QByteArray(svg(name, color or C["text"])))
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    r.render(p, QRectF(0, 0, size * dpr, size * dpr))
    p.end()
    pm.setDevicePixelRatio(dpr)
    return pm


def icon(name: str, color: str | None = None) -> QIcon:
    ic = QIcon()
    for s in (16, 20, 24, 32):
        ic.addPixmap(pixmap(name, s, color or C["text"]), QIcon.Normal)
        ic.addPixmap(pixmap(name, s, C["text_muted"]), QIcon.Disabled)
    return ic


def names() -> list[str]:
    return sorted(_P)
