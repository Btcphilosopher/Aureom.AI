"""Document conversion through a headless LibreOffice."""

from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

from ..core.errors import NotConfigured, StepTimeout, ValidationFailed

_FILTERS = {
    "xlsx": "xlsx:Calc MS Excel 2007 XML",
    "docx": "docx:MS Word 2007 XML",
    "pptx": "pptx:Impress MS PowerPoint 2007 XML",
}


def soffice() -> str | None:
    return shutil.which("soffice") or shutil.which("libreoffice")


def convert(source: Path, to: str, outdir: Path, *, timeout: float = 120) -> Path:
    binary = soffice()
    if not binary:
        raise NotConfigured("document conversion needs LibreOffice ('soffice' was not found)")
    outdir.mkdir(parents=True, exist_ok=True)
    # A private profile lets conversions run side by side and keeps the user's own settings out of it.
    with tempfile.TemporaryDirectory(prefix="genii-lo-") as tmp:
        staging = Path(tmp) / "out"
        cmd = [
            binary, f"-env:UserInstallation=file://{tmp}/profile", "--headless", "--norestore", "--nolockcheck",
            "--convert-to", _FILTERS.get(to, to), "--outdir", str(staging), str(source.resolve()),
        ]  # fmt: skip
        try:
            done = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as exc:
            raise StepTimeout(f"converting {source.name} took longer than {timeout:.0f} seconds") from exc
        produced = staging / f"{source.stem}.{to}"
        if not produced.exists():
            raise ValidationFailed(f"LibreOffice could not convert {source.name} to {to}: {done.stderr.strip()[:300]}")
        target = outdir / produced.name
        if target.resolve() == source.resolve():
            target = outdir / f"{source.stem} (converted).{to}"
        shutil.move(produced, target)
        return target
