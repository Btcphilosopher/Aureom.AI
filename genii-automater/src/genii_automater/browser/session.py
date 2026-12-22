"""One isolated browser context: its own cookies, network policy, downloads, screenshots and action history."""

from __future__ import annotations

import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from typing import Any

from playwright.async_api import BrowserContext, Dialog, Page
from playwright.async_api import Error as PlaywrightError
from playwright.async_api import TimeoutError as PlaywrightTimeout
from pydantic import BaseModel, Field

from ..core.errors import GeniiError, PermissionDenied, StepTimeout, TransientError
from ..security.isolation import safe_filename, unique_path
from ..storage.models import utcnow
from .egress import EgressProxy


class Action(BaseModel):
    """One thing the session did. ``value`` never holds a password; ``commit`` marks consequential clicks."""

    n: int
    at: datetime
    kind: str
    target: dict[str, Any] | None = None
    value: Any = None
    url: str = ""
    located_by: str = ""
    screenshot: str | None = None
    ok: bool = True
    error: str = ""
    ms: int = 0
    commit: bool = False


class SessionReport(BaseModel):
    actions: list[Action]
    screenshots: list[str]
    downloads: list[str]
    blocked_hosts: list[str]
    dialogs: list[str] = Field(default_factory=list)


class BrowserSession:
    def __init__(
        self, context: BrowserContext, page: Page, proxy: EgressProxy, outdir: Path, *, profile: str | None, timeout_ms: int
    ) -> None:  # fmt: skip
        self.context, self.page, self.proxy, self.outdir = context, page, proxy, outdir
        self.profile, self.timeout_ms = profile, timeout_ms
        self.actions: list[Action] = []
        self.screenshots: list[str] = []
        self.downloads: list[str] = []
        self.dialogs: list[str] = []
        self.closed = False
        self.last_status: int | None = None
        context.set_default_timeout(timeout_ms)
        context.on("page", self._adopt)
        self._adopt(page)

    def _adopt(self, page: Page) -> None:
        """Follow pop-ups and new tabs, which stay inside the same context and network policy."""
        self.page = page
        page.on("dialog", self._dialog)
        page.on("close", lambda _: self._drop(page))

    def _drop(self, page: Page) -> None:
        if self.page is page and (rest := [p for p in self.context.pages if p is not page]):
            self.page = rest[-1]

    async def _dialog(self, dialog: Dialog) -> None:
        # A confirm() box is a question for a person. It is dismissed, recorded, and left for them.
        self.dialogs.append(f"{dialog.type}: {dialog.message}")
        await (dialog.accept() if dialog.type in ("alert", "beforeunload") else dialog.dismiss())

    @asynccontextmanager
    async def act(
        self, kind: str, target: dict[str, Any] | None = None, value: Any = None, *, commit: bool = False
    ) -> AsyncIterator[Action]:
        """Record an action and turn browser failures into the platform's error types."""
        action = Action(n=len(self.actions) + 1, at=utcnow(), kind=kind, target=target, value=value, commit=commit)
        self.actions.append(action)
        started = time.monotonic()
        try:
            yield action
        except GeniiError as exc:
            action.ok, action.error = False, exc.message
            raise
        except PlaywrightTimeout as exc:
            action.ok, action.error = False, "timed out"
            raise StepTimeout(f"the page did not respond in time ({kind})", target=target, url=self.page.url) from exc
        except PlaywrightError as exc:
            action.ok, action.error = False, str(exc).splitlines()[0][:300]
            if self.closed:
                raise TransientError("the browser session was closed") from exc
            raise TransientError(f"the browser could not complete '{kind}': {action.error}", url=self.page.url) from exc
        finally:
            action.url = self.page.url
            action.ms = round((time.monotonic() - started) * 1000)

    def refuse_if_blocked(self, before: int) -> None:
        """Raise when the current page is a blocked one (``before``: length of the blocked list earlier)."""
        new = self.proxy.blocked[before:]
        if new and (self.page.url.startswith("chrome-error:") or self.last_status == 403):
            raise PermissionDenied(f"the site led to '{new[-1]}', which is not on this session's domain allowlist")

    async def screenshot(self, name: str, *, full_page: bool = False) -> str:
        path = self.outdir / "screenshots" / f"{len(self.screenshots) + 1:03d}-{safe_filename(name)}.png"
        path.parent.mkdir(parents=True, exist_ok=True)
        secret = self.page.locator('input[type="password"], input[autocomplete="one-time-code"]')
        await self.page.screenshot(path=str(path), full_page=full_page, mask=[secret], animations="disabled")
        self.screenshots.append(str(path))
        if self.actions:
            self.actions[-1].screenshot = str(path)
        return str(path)

    def download_path(self, suggested: str) -> Path:
        folder = self.outdir / "downloads"
        folder.mkdir(parents=True, exist_ok=True)
        return unique_path(folder / safe_filename(suggested, "download"))

    def report(self) -> SessionReport:
        return SessionReport(
            actions=self.actions, screenshots=self.screenshots, downloads=self.downloads, dialogs=self.dialogs,
            blocked_hosts=sorted(set(self.proxy.blocked)),
        )  # fmt: skip

    async def close(self) -> None:
        if not self.closed:
            self.closed = True
            try:
                await self.context.close()
            except PlaywrightError:
                pass
            await self.proxy.stop()
