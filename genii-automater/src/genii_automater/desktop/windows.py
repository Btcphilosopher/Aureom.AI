"""Finding, waiting for and switching between windows."""

from __future__ import annotations

import re
import time

from ..core.errors import NotFound, StepTimeout, ValidationFailed
from .controller import DesktopBackend, Window


def matching(backend: DesktopBackend, title: str) -> list[Window]:
    pattern = re.compile(re.escape(title), re.I)
    return [w for w in backend.windows() if pattern.search(w.title)]


def wait_for_window(backend: DesktopBackend, title: str, timeout: float = 45.0) -> Window:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if found := matching(backend, title):
            return found[-1]
        time.sleep(0.25)
    titles = ", ".join(repr(w.title) for w in backend.windows()) or "none"
    raise StepTimeout(f"no window titled '{title}' appeared (open windows: {titles})")


def wait_until_gone(backend: DesktopBackend, title: str, timeout: float = 20.0) -> None:
    deadline = time.monotonic() + timeout
    while matching(backend, title):
        if time.monotonic() > deadline:
            raise StepTimeout(f"the window '{title}' did not close")
        time.sleep(0.2)


def switch_to(backend: DesktopBackend, title: str) -> Window:
    found = matching(backend, title)
    if not found:
        raise NotFound(f"no open window is titled '{title}'")
    if len({w.title for w in found}) > 1:
        raise ValidationFailed(f"several windows match '{title}': {', '.join(w.title for w in found)}")
    backend.activate(found[-1].id)
    return found[-1]


def open_dialogs(backend: DesktopBackend) -> list[Window]:
    return [w for w in backend.windows() if w.dialog]
