"""OCR through Tesseract. Returns positioned words so OCR'd pages use the same layout code as text PDFs."""

from __future__ import annotations

import csv
import io
import os
import shutil
import subprocess

from PIL import Image, ImageOps

from ..core.errors import NotConfigured, ValidationFailed
from .layout import Word


def ocr_available() -> bool:
    return shutil.which("tesseract") is not None


def ocr_words(
    image: Image.Image, *, page: int = 1, scale: float = 1.0, psm: int = 6, timeout: float = 90
) -> tuple[list[Word], float]:
    """Words in ``image`` (coordinates divided by ``scale``) and their mean confidence, 0 to 1."""
    if not ocr_available():
        raise NotConfigured("OCR needs the Tesseract binary (package 'tesseract-ocr')")
    grey = ImageOps.autocontrast(ImageOps.grayscale(image))
    if grey.width < 1400:
        factor = 1400 / grey.width
        grey = grey.resize((1400, int(grey.height * factor)), Image.Resampling.LANCZOS)
        scale *= factor
    buffer = io.BytesIO()
    grey.save(buffer, "PNG")
    try:
        # One thread per page: several Tesseract processes with a thread per core each all but stop one another.
        done = subprocess.run(
            ["tesseract", "stdin", "stdout", "--psm", str(psm), "tsv"],
            input=buffer.getvalue(), capture_output=True, timeout=timeout, check=False,
            env={**os.environ, "OMP_THREAD_LIMIT": "1"},
        )  # fmt: skip
    except subprocess.TimeoutExpired:
        raise ValidationFailed(f"page {page} could not be read: OCR took longer than {timeout:.0f} seconds") from None
    if done.returncode:
        raise ValidationFailed(f"OCR failed on page {page}: {done.stderr.decode(errors='replace')[-300:]}")
    words, scores = [], []
    rows = csv.DictReader(io.StringIO(done.stdout.decode("utf-8")), delimiter="\t", quoting=csv.QUOTE_NONE)
    for row in rows:
        text, conf = row["text"] or "", float(row["conf"])
        if not text.strip() or conf < 20:
            continue
        x, y, w, h = (float(row[k]) / scale for k in ("left", "top", "width", "height"))
        words.append(Word(text=text, x0=x, y0=y, x1=x + w, y1=y + h, page=page, confidence=conf / 100))
        scores.append(conf / 100)
    return words, (sum(scores) / len(scores) if scores else 0.0)
