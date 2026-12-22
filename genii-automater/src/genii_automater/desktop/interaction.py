"""A desktop session: a short, declared list of actions carried out one at a time and recorded."""

from __future__ import annotations

import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Literal, Self

from pydantic import BaseModel, Field, model_validator

from ..core.errors import GeniiError, PermissionDenied, ValidationFailed, VerificationFailed
from ..security.commitment import commits
from ..security.isolation import safe_filename
from . import screenshots, windows
from .controller import DesktopBackend, Window

ActionKind = Literal[
    "launch", "wait_window", "switch_window", "close_window", "type", "press", "click", "click_text", "menu",
    "file_dialog", "copy", "paste", "set_clipboard", "verify_text", "verify_window", "wait",
]  # fmt: skip
_NEEDS: dict[str, str] = {
    "launch": "app", "wait_window": "window", "switch_window": "window", "close_window": "window", "verify_window": "window",
    "type": "text", "press": "keys", "click_text": "text", "set_clipboard": "text", "verify_text": "text", "file_dialog": "path",
}  # fmt: skip


class DesktopAction(BaseModel):
    kind: ActionKind
    app: str | None = None
    args: list[str] = Field(default_factory=list)
    window: str | None = Field(None, description="Part of a window title")
    text: str | None = None
    keys: str | None = Field(None, description="Key combination such as ctrl+s or Return")
    path: str | None = None
    menu: list[str] = Field(default_factory=list, description="Menu path, for example ['File', 'Print']")
    x: int | None = None
    y: int | None = None
    nth: int | None = None
    double: bool = False
    seconds: float = Field(0.5, le=30)
    timeout: float = Field(45, le=180)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        need = _NEEDS.get(self.kind)
        if need and not getattr(self, need):
            raise ValueError(f"'{self.kind}' needs '{need}'")
        if self.kind == "menu" and not self.menu:
            raise ValueError("'menu' needs a menu path")
        if self.kind == "click" and (self.x is None or self.y is None):
            raise ValueError("'click' needs x and y")
        return self

    @property
    def consequential(self) -> bool:
        """Clicking words like Send, Pay or Delete. Saving a file inside the workspace does not count."""
        words = self.text if self.kind == "click_text" else self.menu[-1] if self.kind == "menu" else ""
        return bool(words) and commits(words or "") and not (words or "").lower().startswith(("save", "close"))

    def describe(self) -> str:
        detail = (
            self.app
            or self.window
            or self.text
            or self.keys
            or self.path
            or " > ".join(self.menu)
            or (f"{self.x}, {self.y}" if self.x is not None else "")
        )
        return f"{self.kind.replace('_', ' ')} {detail}".strip()


class DesktopSession:
    def __init__(
        self, backend: DesktopBackend, outdir: Path, cwd: Path, *, resolve: Callable[[str], Path] | None = None
    ) -> None:
        self.backend, self.outdir, self.cwd = backend, outdir, cwd
        self.log: list[dict[str, Any]] = []
        self.screenshots: list[str] = []
        self._resolve = resolve or (lambda p: Path(p))

    def __enter__(self) -> DesktopSession:
        self.backend.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.backend.stop()

    def capture(self, name: str) -> str:
        path = self.outdir / "screenshots" / f"{len(self.screenshots) + 1:03d}-{safe_filename(name)}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        self.backend.screenshot().save(path)
        self.screenshots.append(str(path))
        return str(path)

    def run(
        self, actions: list[DesktopAction], *, allow_commit: bool = False, checkpoint: Callable[[str], None] | None = None
    ) -> dict[str, Any]:  # fmt: skip
        """Carry out ``actions`` in order. ``checkpoint`` is called before each one and may stop the run."""
        if not allow_commit and (risky := [a.describe() for a in actions if a.consequential]):
            raise PermissionDenied(f"these actions need a Level 4 step: {'; '.join(risky)}")
        found: list[str] = []
        for action in actions:
            if checkpoint:
                checkpoint(action.describe())
            started = time.monotonic()
            entry: dict[str, Any] = {"action": action.describe(), "ok": True}
            self.log.append(entry)
            try:
                if (text := self._do(action)) is not None:
                    found.append(text)
            except GeniiError as exc:
                entry.update(ok=False, error=exc.message, screenshot=self.capture("problem"))
                raise
            entry["ms"] = round((time.monotonic() - started) * 1000)
            if action.kind not in ("wait", "press"):
                entry["screenshot"] = self.capture(action.kind)
        return {
            "actions": self.log,
            "screenshots": self.screenshots,
            "windows": [w.title for w in self.backend.windows()],
            "text": found,
        }

    def _region(self, action: DesktopAction) -> screenshots.Region | None:
        if not action.window:
            return None
        w = windows.switch_to(self.backend, action.window)
        return _region(w)

    def _do(self, a: DesktopAction) -> str | None:
        b = self.backend
        if a.kind == "launch":
            b.launch(str(a.app), [str(self._resolve(x)) if x.startswith("file:") else x for x in a.args], self.cwd)
            if a.window:
                b.activate(windows.wait_for_window(b, a.window, a.timeout).id)
        elif a.kind in ("wait_window", "verify_window"):
            windows.wait_for_window(b, str(a.window), a.timeout)
        elif a.kind == "switch_window":
            windows.switch_to(b, str(a.window))
        elif a.kind == "close_window":
            b.close_window(windows.switch_to(b, str(a.window)).id)
            windows.wait_until_gone(b, str(a.window))
        elif a.kind == "type":
            b.type_text(str(a.text))
        elif a.kind == "press":
            b.press(str(a.keys))
        elif a.kind == "click":
            b.click(int(a.x or 0), int(a.y or 0), count=2 if a.double else 1)
        elif a.kind == "click_text":
            x, y = screenshots.find_text(b.screenshot(), str(a.text), self._region(a), nth=a.nth)
            b.click(x, y, count=2 if a.double else 1)
        elif a.kind == "menu":
            for name in a.menu:
                x, y = screenshots.find_text(b.screenshot(), name, nth=a.nth)
                b.click(x, y)
                time.sleep(0.4)
        elif a.kind == "file_dialog":
            self._file_dialog(str(a.path), a.window, a.timeout)
        elif a.kind == "copy":
            b.set_clipboard("")
            b.press("ctrl+c")
            time.sleep(0.3)
            return b.get_clipboard()
        elif a.kind == "set_clipboard":
            b.set_clipboard(str(a.text))
        elif a.kind == "paste":
            if a.text:
                b.set_clipboard(a.text)
            b.press("ctrl+v")
            time.sleep(0.3)
        elif a.kind == "verify_text":
            self._verify_text(str(a.text), a)
        elif a.kind == "wait":
            time.sleep(a.seconds)
        return None

    def _file_dialog(self, path: str, title: str | None, timeout: float) -> None:
        """Type a full path into an open or save dialog and accept it."""
        target = self._resolve(path)
        if title:
            dialog = windows.wait_for_window(self.backend, title, timeout)
        else:
            dialogs = windows.open_dialogs(self.backend)
            if not dialogs:
                raise ValidationFailed("no file dialog is open")
            dialog = dialogs[-1]
        self.backend.activate(dialog.id)
        time.sleep(0.3)
        self.backend.press("ctrl+a")
        self.backend.type_text(str(target))
        self.backend.press("Return")
        deadline = time.monotonic() + 15
        while dialog.id in {w.id for w in self.backend.windows()}:
            if time.monotonic() > deadline:
                raise VerificationFailed(f"the dialog '{dialog.title}' did not accept the path")
            time.sleep(0.2)

    def _verify_text(self, text: str, a: DesktopAction) -> None:
        deadline = time.monotonic() + min(a.timeout, 15)
        wanted = "".join(c for c in text.lower() if c.isalnum())
        while True:
            seen = screenshots.screen_text(self.backend.screenshot(), self._region(a))
            if wanted in "".join(c for c in seen.lower() if c.isalnum()):
                return
            if time.monotonic() > deadline:
                raise VerificationFailed(f"'{text}' is not visible on screen")
            time.sleep(0.5)


def _region(w: Window) -> screenshots.Region:
    return screenshots.Region(x=max(w.x, 0), y=max(w.y, 0), width=w.width, height=w.height)
