"""Original demo assets, generated procedurally (no third-party content).

Licence of the generated files: CC0-1.0, created by this program.
"""
from __future__ import annotations

import math
import random
from pathlib import Path

from ..core.imageio import linear_to_srgb, write_hdr, write_png

GLYPHS = {  # 5×7 pixel font, original
    "A": ["01110", "10001", "10001", "11111", "10001", "10001", "10001"],
    "R": ["11110", "10001", "10001", "11110", "10100", "10010", "10001"],
    "C": ["01111", "10000", "10000", "10000", "10000", "10000", "01111"],
    "D": ["11110", "10001", "10001", "10001", "10001", "10001", "11110"],
    "I": ["11111", "00100", "00100", "00100", "00100", "00100", "11111"],
    "U": ["10001", "10001", "10001", "10001", "10001", "10001", "01110"],
    "M": ["10001", "11011", "10101", "10101", "10001", "10001", "10001"],
    " ": ["00000"] * 7,
}


def studio_hdr(path: Path, width: int = 512, height: int = 256) -> Path:
    """Equirectangular studio environment: charcoal surround, a large soft top
    light, two side softboxes and a faint warm floor bounce (linear RGB)."""
    px = []
    for j in range(height):
        lat = math.pi * (0.5 - (j + 0.5) / height)            # +pi/2 top .. -pi/2 bottom
        for i in range(width):
            lon = 2 * math.pi * ((i + 0.5) / width) - math.pi
            base = 0.018 + 0.03 * max(0.0, math.sin(lat))
            r = g = b = base
            if lat < 0:
                warm = 0.025 * (1 + math.sin(-lat))
                r, g, b = r + warm * 1.2, g + warm, b + warm * 0.7
            top = math.exp(-((lat - 1.35) / 0.18) ** 2) * 3.0
            r, g, b = r + top, g + top, b + top * 1.02
            for c_lon, tint in ((math.radians(65), (4.2, 4.0, 3.7)), (math.radians(-110), (2.2, 2.4, 2.8))):
                d_lon = math.atan2(math.sin(lon - c_lon), math.cos(lon - c_lon))
                if abs(d_lon) < 0.32 and 0.05 < lat < 0.75:
                    edge = min(1.0, (0.32 - abs(d_lon)) / 0.06) * min(1.0, (lat - 0.05) / 0.06, (0.75 - lat) / 0.06)
                    r, g, b = r + tint[0] * edge, g + tint[1] * edge, b + tint[2] * edge
            px += [r, g, b]
    write_hdr(path, width, height, px)
    return path


def logo_png(path: Path, text: str = "ARCADIUM", scale: int = 8, background_linear=(0.035, 0.045, 0.07),
             ink=(196, 123, 75)) -> Path:
    """Copper pixel-font wordmark on the body paint colour (sRGB PNG)."""
    gw, gh, gap, pad = 5, 7, 1, 2
    cols = len(text) * (gw + gap) - gap + 2 * pad
    rows = gh + 2 * pad
    w, h = cols * scale, rows * scale
    bg = tuple(round(linear_to_srgb(c) * 255) for c in background_linear)
    pixels = []
    for y in range(h):
        gy = y // scale - pad
        for x in range(w):
            gx = x // scale - pad
            on = False
            if 0 <= gy < gh and gx >= 0:
                ci, cx = divmod(gx, gw + gap)
                if ci < len(text) and cx < gw:
                    on = GLYPHS.get(text[ci], GLYPHS[" "])[gy][cx] == "1"
            pixels += list(ink if on else bg)
    write_png(path, w, h, pixels, 3)
    return path


def brushed_roughness_png(path: Path, size: int = 256, seed: int = 7) -> Path:
    """Greyscale streak noise for a roughness map (data texture, Non-Color)."""
    rng = random.Random(seed)
    rows = []
    for y in range(size):
        v = 0.3 + 0.25 * rng.random()
        row = []
        for x in range(size):
            v = 0.92 * v + 0.08 * (0.3 + 0.25 * rng.random())
            row.append(int(255 * v))
        rows.append(row)
    write_png(path, size, size, [p for r in rows for p in r], 1)
    return path


def heightmap_png(path: Path, size: int = 64, seed: int = 3) -> Path:
    """Smooth rolling hills for the terrain tool test."""
    rng = random.Random(seed)
    waves = [(rng.uniform(1, 4), rng.uniform(1, 4), rng.uniform(0, 6.28), rng.uniform(0.2, 1)) for _ in range(5)]
    px = []
    for y in range(size):
        for x in range(size):
            u, v = x / size, y / size
            hgt = sum(a * math.sin(fx * u * 6.28 + p) * math.cos(fy * v * 6.28 + p) for fx, fy, p, a in waves)
            px.append(int(127 + 120 * max(-1, min(1, hgt / 2.5))))
    write_png(path, size, size, px, 1)
    return path
