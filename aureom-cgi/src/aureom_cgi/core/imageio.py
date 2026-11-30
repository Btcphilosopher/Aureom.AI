"""Minimal, dependency-free image inspection and PNG coding.

* :func:`inspect_image` reads only headers (PNG, JPEG, OpenEXR, Radiance HDR)
  to report format, dimensions, channel layout and alpha presence. It never
  decodes untrusted pixel data and enforces a header-size limit.
* :func:`read_png` decodes non-interlaced 8/16-bit greyscale, grey+alpha, RGB
  and RGBA PNGs (used for height maps and tests).
* :func:`write_png` writes 8-bit RGB/RGBA (thumbnails, generated assets).
* :func:`write_hdr` writes Radiance RGBE (generated environment images).
"""
from __future__ import annotations

import math
import struct
import zlib
from pathlib import Path

PNG_SIG = b"\x89PNG\r\n\x1a\n"
EXR_MAGIC = b"\x76\x2f\x31\x01"


class ImageError(ValueError):
    pass


def inspect_image(path: str | Path) -> dict:
    p = Path(path)
    with open(p, "rb") as f:
        head = f.read(64 * 1024)
    if head.startswith(PNG_SIG):
        return _inspect_png(head)
    if head[:3] == b"\xff\xd8\xff":
        return _inspect_jpeg(p)
    if head.startswith(EXR_MAGIC):
        return _inspect_exr(head)
    if head.startswith(b"#?RADIANCE") or head.startswith(b"#?RGBE"):
        return _inspect_hdr(head)
    raise ImageError(f"{p.name}: not a recognised PNG, JPEG, OpenEXR or Radiance HDR file")


def _inspect_png(head: bytes) -> dict:
    if len(head) < 33 or head[12:16] != b"IHDR":
        raise ImageError("PNG is truncated or missing its IHDR chunk")
    w, h, depth, ctype, _comp, _filt, interlace = struct.unpack(">IIBBBBB", head[16:29])
    channels = {0: 1, 2: 3, 3: 3, 4: 2, 6: 4}.get(ctype)
    if channels is None or w == 0 or h == 0:
        raise ImageError("PNG header is invalid")
    has_alpha = ctype in (4, 6) or b"tRNS" in head
    return {"format": "PNG", "width": w, "height": h, "bit_depth": depth, "channels": channels,
            "has_alpha": has_alpha, "interlaced": bool(interlace), "color_type": ctype}


def _inspect_jpeg(p: Path) -> dict:
    with open(p, "rb") as f:
        data = f.read(4 * 1024 * 1024)
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
            i += 2
            continue
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            depth, h, w, comps = struct.unpack(">BHHB", data[i + 4:i + 10])
            return {"format": "JPEG", "width": w, "height": h, "bit_depth": depth, "channels": comps, "has_alpha": False}
        i += 2 + seg_len
    raise ImageError("JPEG has no frame header (truncated or corrupt)")


def _inspect_exr(head: bytes) -> dict:
    i = 8
    attrs = {}
    while i < len(head):
        end = head.find(b"\x00", i)
        if end < 0:
            break
        name = head[i:end].decode("latin-1")
        if not name:
            break
        tend = head.find(b"\x00", end + 1)
        atype = head[end + 1:tend].decode("latin-1")
        size = struct.unpack("<i", head[tend + 1:tend + 5])[0]
        value = head[tend + 5:tend + 5 + size]
        attrs[name] = (atype, value)
        i = tend + 5 + size
    if "dataWindow" not in attrs or "channels" not in attrs:
        raise ImageError("OpenEXR header is missing dataWindow/channels")
    xmin, ymin, xmax, ymax = struct.unpack("<iiii", attrs["dataWindow"][1][:16])
    chans, raw, j = [], attrs["channels"][1], 0
    while j < len(raw) and raw[j] != 0:
        e = raw.find(b"\x00", j)
        chans.append(raw[j:e].decode("latin-1"))
        j = e + 1 + 16
    return {"format": "OPEN_EXR", "width": xmax - xmin + 1, "height": ymax - ymin + 1, "channels": len(chans),
            "channel_names": chans, "has_alpha": any(c.split(".")[-1] == "A" for c in chans)}


def _inspect_hdr(head: bytes) -> dict:
    for line in head.split(b"\n")[1:64]:
        parts = line.split()
        if len(parts) == 4 and parts[0] in (b"-Y", b"+Y"):
            return {"format": "HDR", "width": int(parts[3]), "height": int(parts[1]), "channels": 3, "has_alpha": False}
    raise ImageError("Radiance HDR resolution line not found")


# ------------------------------------------------------------------ PNG decode
def _paeth(a, b, c):
    p = a + b - c
    pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
    if pa <= pb and pa <= pc:
        return a
    return b if pb <= pc else c


def read_png(path: str | Path, max_pixels: int = 64_000_000) -> dict:
    """Decode a PNG to {'width','height','channels','bit_depth','pixels'}.
    ``pixels`` is a flat list of ints (row-major, channel-interleaved)."""
    data = Path(path).read_bytes()
    if not data.startswith(PNG_SIG):
        raise ImageError("not a PNG file")
    i, idat, info = 8, [], None
    while i < len(data):
        if i + 8 > len(data):
            raise ImageError("PNG is truncated")
        length, ctype = struct.unpack(">I4s", data[i:i + 8])
        body = data[i + 8:i + 8 + length]
        if ctype == b"IHDR":
            info = struct.unpack(">IIBBBBB", body)
        elif ctype == b"IDAT":
            idat.append(body)
        elif ctype == b"IEND":
            break
        i += 12 + length
    if info is None:
        raise ImageError("PNG has no IHDR")
    w, h, depth, color_type, _c, _f, interlace = info
    if interlace:
        raise ImageError("interlaced PNGs are not supported for height maps")
    if color_type == 3:
        raise ImageError("palette PNGs are not supported for height maps; save as greyscale")
    ch = {0: 1, 2: 3, 4: 2, 6: 4}[color_type]
    if depth not in (8, 16):
        raise ImageError(f"PNG bit depth {depth} not supported")
    if w * h > max_pixels:
        raise ImageError(f"PNG is {w}×{h}; exceeds the {max_pixels} pixel limit")
    raw = zlib.decompress(b"".join(idat))
    bpp = ch * depth // 8
    stride = w * bpp
    out = bytearray()
    prev = bytearray(stride)
    pos = 0
    for _ in range(h):
        ftype = raw[pos]
        line = bytearray(raw[pos + 1:pos + 1 + stride])
        pos += 1 + stride
        for x in range(stride):
            a = line[x - bpp] if x >= bpp else 0
            b = prev[x]
            c = prev[x - bpp] if x >= bpp else 0
            if ftype == 1:
                line[x] = (line[x] + a) & 0xFF
            elif ftype == 2:
                line[x] = (line[x] + b) & 0xFF
            elif ftype == 3:
                line[x] = (line[x] + ((a + b) >> 1)) & 0xFF
            elif ftype == 4:
                line[x] = (line[x] + _paeth(a, b, c)) & 0xFF
        out += line
        prev = line
    if depth == 16:
        pixels = list(struct.unpack(">%dH" % (len(out) // 2), bytes(out)))
    else:
        pixels = list(out)
    return {"width": w, "height": h, "channels": ch, "bit_depth": depth, "pixels": pixels}


def _chunk(tag: bytes, body: bytes) -> bytes:
    return struct.pack(">I", len(body)) + tag + body + struct.pack(">I", zlib.crc32(tag + body) & 0xFFFFFFFF)


def write_png(path: str | Path, width: int, height: int, pixels, channels: int = 3) -> None:
    """Write 8-bit greyscale (1), RGB (3) or RGBA (4) PNG from flat ints 0..255."""
    ctype = {1: 0, 3: 2, 4: 6}[channels]
    stride = width * channels
    rows = bytearray()
    px = bytes(bytearray(int(max(0, min(255, v))) for v in pixels))
    if len(px) != stride * height:
        raise ImageError("pixel count does not match dimensions")
    for y in range(height):
        rows.append(0)
        rows += px[y * stride:(y + 1) * stride]
    data = PNG_SIG + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, ctype, 0, 0, 0))
    data += _chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + _chunk(b"IEND", b"")
    Path(path).write_bytes(data)


def write_hdr(path: str | Path, width: int, height: int, rgb_float) -> None:
    """Write an uncompressed Radiance RGBE image from flat linear floats."""
    out = bytearray(b"#?RADIANCE\nFORMAT=32-bit_rle_rgbe\n\n")
    out += f"-Y {height} +X {width}\n".encode()
    for i in range(0, len(rgb_float), 3):
        r, g, b = rgb_float[i:i + 3]
        v = max(r, g, b)
        if v < 1e-32:
            out += b"\x00\x00\x00\x00"
        else:
            m, e = math.frexp(v)
            s = m * 256.0 / v
            out += bytes((int(r * s), int(g * s), int(b * s), e + 128))
    Path(path).write_bytes(bytes(out))


def srgb_to_linear(c: float) -> float:
    return c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4


def linear_to_srgb(c: float) -> float:
    c = max(0.0, c)
    return c * 12.92 if c <= 0.0031308 else 1.055 * (c ** (1 / 2.4)) - 0.055
