"""Checks what this computer can do, and says how to add what is missing."""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import os
import platform
import shutil
import stat
import sys
from dataclasses import dataclass
from typing import Any

from .config import Settings


@dataclass
class Finding:
    name: str
    #: ok, optional (something extra is unavailable) or problem (a core function does not work)
    status: str
    detail: str
    remedy: str = ""


async def examine(settings: Settings) -> list[Finding]:
    from .api.app import frontend_dir
    from .core.runtime import Runtime
    from .desktop.controller import availability
    from .documents.ocr import ocr_available
    from .office.convert import soffice

    found: list[Finding] = []

    def add(name: str, ok: bool, detail: str, remedy: str = "", *, core: bool = False) -> None:
        found.append(Finding(name, "ok" if ok else "problem" if core else "optional", detail, "" if ok else remedy))

    add("Python", sys.version_info >= (3, 12), platform.python_version(), "install Python 3.12 or newer", core=True)
    rt = None
    try:
        rt = Runtime(settings)
        try:
            rt.db.migrate(automatic=settings.env == "local")
            add("Database", True, f"{rt.db.engine.dialect.name}, schema up to date")
        except Exception as exc:
            add(
                "Database",
                False,
                str(exc).splitlines()[0],
                "check GENII_DATABASE_URL, then run: genii-automater migrate",
                core=True,
            )
        key = settings.home / "master.key"
        if settings.master_key:
            add("Encryption key", True, "from GENII_MASTER_KEY")
        else:
            private = os.name == "nt" or stat.S_IMODE(key.stat().st_mode) == 0o600
            add(
                "Encryption key",
                private,
                f"{key} (keep a backup: stored secrets cannot be read without it)",
                f"chmod 600 {key}",
                core=True,
            )
        if settings.queue_backend == "celery":
            await _redis(settings, add)
        await _browser(rt, add)
        add(
            "LibreOffice",
            soffice() is not None,
            soffice() or "not found",
            "install LibreOffice to convert between Office formats and PDF",
        )
        add(
            "Text recognition",
            ocr_available(),
            "Tesseract" if ocr_available() else "not found",
            "install tesseract-ocr to read scanned documents",
        )
        ok, why = availability(settings)
        add("Desktop automation", ok, why, "on Linux: apt-get install xvfb openbox xdotool xclip x11-utils")
        status = rt.router.status()
        add(
            "Language model",
            status["available"],
            f"{status['provider']}, {status['model']}" if status["available"] else status["reason"],
            "optional; built-in rules plan the common kinds of work",
        )
        for s in await rt.genii.statuses():
            add(
                s["title"],
                s["connected"],
                s["detail"] if s["implementation"] != "built-in" else f"built in: {s['detail']}",
                "optional; see GENII.md to connect it",
            )
        add(
            "Label encoder",
            True,
            f"{rt.label_matcher.encoder.name}{'' if importlib.util.find_spec('torch') else '; for a trained one install genii-automater[neural]'}",
            "optional: pip install 'genii-automater[neural]', then genii-automater train-matcher",
        )
    finally:
        if rt:
            await rt.close()
    add(
        "Control centre",
        (d := frontend_dir(settings)) is not None,
        str(d) if d else "not built",
        "cd frontend && npm ci && npm run build",
    )
    free = shutil.disk_usage(settings.home if settings.home.exists() else ".").free / 2**30
    add("Free disk space", free > 1, f"{free:.1f} GB", "free some space", core=True)
    return found


async def _redis(settings: Settings, add: Any) -> None:
    try:
        from redis.asyncio import Redis

        assert settings.redis_url
        client = Redis.from_url(settings.redis_url)
        await client.ping()
        await client.aclose()
        add("Redis", True, "answering")
    except Exception as exc:
        add("Redis", False, str(exc), "check GENII_REDIS_URL and pip install 'genii-automater[queue]'", core=True)


async def _browser(rt: Any, add: Any) -> None:
    try:
        browser = await asyncio.wait_for(rt.browsers._browser(True), 30)
        add("Browser", True, f"{rt.settings.browser_engine} {browser.version}")
    except Exception as exc:
        text = str(exc).strip().splitlines()
        add(
            "Browser",
            False,
            text[0] if text else type(exc).__name__,
            f"playwright install {rt.settings.browser_engine}",
            core=True,
        )
    with contextlib.suppress(Exception):
        await rt.browsers.close()
