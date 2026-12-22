"""Seeing the screen: finding words in it and telling whether it has changed."""

from __future__ import annotations

import re

from PIL import Image, ImageChops
from pydantic import BaseModel

from ..core.errors import NotFound, ValidationFailed
from ..documents.layout import Word
from ..documents.ocr import ocr_words


class Region(BaseModel):
    x: int
    y: int
    width: int
    height: int


def read_words(image: Image.Image, region: Region | None = None) -> list[Word]:
    """Words on screen in screen coordinates. Small interface text is enlarged before it is read."""
    x0, y0 = (region.x, region.y) if region else (0, 0)
    if region:
        image = image.crop((x0, y0, x0 + region.width, y0 + region.height))
    big = image.resize((image.width * 3, image.height * 3), Image.Resampling.LANCZOS)
    words, _ = ocr_words(big, scale=3.0, psm=11)
    return [Word(w.text, w.x0 + x0, w.y0 + y0, w.x1 + x0, w.y1 + y0, confidence=w.confidence) for w in words]


def _clean(text: str) -> str:
    return re.sub(r"\W", "", text.lower())


def find_text(
    image: Image.Image, text: str, region: Region | None = None, *, nth: int | None = None
) -> tuple[int, int]:
    wanted = [_clean(w) for w in text.split() if _clean(w)]
    words = read_words(image, region)
    clean = [_clean(w.text) for w in words]
    hits = [words[i : i + len(wanted)] for i in range(len(words)) if clean[i : i + len(wanted)] == wanted]
    if not hits:
        raise NotFound(f"'{text}' is not visible on screen")
    if len(hits) > 1 and nth is None:
        raise ValidationFailed(f"'{text}' appears {len(hits)} times on screen; say which one with nth")
    if nth is not None and nth > len(hits):
        raise NotFound(f"'{text}' appears only {len(hits)} times on screen")
    hit = hits[(nth or 1) - 1]
    return round((hit[0].x0 + hit[-1].x1) / 2), round((min(w.y0 for w in hit) + max(w.y1 for w in hit)) / 2)


def screen_text(image: Image.Image, region: Region | None = None) -> str:
    return " ".join(w.text for w in read_words(image, region))


def changed(before: Image.Image, after: Image.Image, threshold: float = 0.0005) -> bool:
    """Whether more than ``threshold`` of the pixels differ (a blinking cursor stays below it)."""
    if before.size != after.size:
        return True
    histogram = ImageChops.difference(before, after).convert("L").histogram()
    return sum(histogram[16:]) / (before.width * before.height) > threshold
