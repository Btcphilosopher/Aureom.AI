"""Starts the browser, opens isolated sessions, and keeps named profiles."""

from __future__ import annotations

import asyncio
import contextlib
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from playwright.async_api import Browser, Playwright, async_playwright
from playwright.async_api import Error as PlaywrightError
from sqlalchemy import select

from ..config import Settings
from ..core.errors import NotConfigured, NotFound, ValidationFailed
from ..security.isolation import NetworkGuard
from ..security.secrets import Vault
from ..storage.database import Database
from ..storage.models import BrowserProfile, new_id
from .egress import EgressProxy
from .session import BrowserSession


class BrowserManager:
    def __init__(self, settings: Settings, db: Database, vault: Vault) -> None:
        self.settings, self.db, self.vault = settings, db, vault
        self.sessions: dict[str, BrowserSession] = {}
        self._playwright: Playwright | None = None
        self._browsers: dict[bool, Browser] = {}
        self._lock = asyncio.Lock()
        self._slots = asyncio.Semaphore(settings.browser_max_sessions)
        self._counter = 0

    async def _browser(self, headless: bool) -> Browser:
        async with self._lock:
            current = self._browsers.get(headless)
            if current and current.is_connected():
                return current
            if self._playwright is None:
                self._playwright = await async_playwright().start()
            kind = getattr(self._playwright, self.settings.browser_engine)
            args = ["--disable-quic", "--force-webrtc-ip-handling-policy=disable_non_proxied_udp"]
            options: dict[str, Any] = {"headless": headless}
            if self.settings.browser_engine == "chromium":
                options["args"] = args
            if path := os.environ.get("GENII_BROWSER_EXECUTABLE"):
                options["executable_path"] = path
            try:
                self._browsers[headless] = await kind.launch(**options)
            except PlaywrightError as exc:
                raise NotConfigured(
                    "the browser could not be started. Install it with: python -m playwright install chromium",
                    reason=str(exc).splitlines()[0],
                ) from exc
            return self._browsers[headless]

    @asynccontextmanager
    async def session(
        self, *, org_id: str, outdir: Path, allowed_domains: list[str], profile: str | None = None, headless: bool | None = None,
    ) -> AsyncIterator[BrowserSession]:  # fmt: skip
        """An isolated session, closed on exit. A persistent profile's sign-in state is saved, encrypted."""
        row = self.profile(org_id, profile) if profile else None
        if row:
            # A profile's own list is a ceiling: a workflow can narrow it but not add to it.
            allowed = [d for d in allowed_domains if _covered(d, row["allowed_domains"])] or row["allowed_domains"]
        else:
            allowed = allowed_domains
        if not allowed:
            raise ValidationFailed("a browser session needs at least one allowed domain")
        guard = NetworkGuard(allowed, self.settings.allowed_private_hosts)
        async with self._slots:
            browser = await self._browser(self.settings.browser_headless if headless is None else headless)
            proxy = EgressProxy(guard, self.settings.browser_upstream_proxy)
            address = await proxy.start()
            session: BrowserSession | None = None
            key = ""
            try:
                context = await browser.new_context(
                    proxy={"server": address, "bypass": "<-loopback>"}, accept_downloads=True, locale="en-GB",
                    service_workers="block", viewport={"width": 1280, "height": 900},
                    storage_state=self._state(org_id, profile) if row and row["persist_session"] else None,
                )  # fmt: skip
                session = BrowserSession(
                    context, await context.new_page(), proxy, outdir, profile=profile, timeout_ms=self.settings.browser_timeout_ms
                )  # fmt: skip
                self._counter += 1
                key = f"browser-{self._counter}"
                self.sessions[key] = session
                yield session
                if row and row["persist_session"] and not session.closed:
                    await self._save_state(org_id, str(profile), session)
            finally:
                self.sessions.pop(key, None)
                if session:
                    await session.close()
                else:
                    await proxy.stop()

    async def terminate_all(self) -> None:
        for session in list(self.sessions.values()):
            await session.close()

    async def close(self) -> None:
        await self.terminate_all()
        for browser in self._browsers.values():
            with contextlib.suppress(PlaywrightError):
                await browser.close()
        self._browsers.clear()
        if self._playwright:
            await self._playwright.stop()
            self._playwright = None

    # --- profiles ---

    def save_profile(
        self, org_id: str, name: str, allowed_domains: list[str], persist_session: bool, user_id: str
    ) -> dict[str, Any]:
        domains = [d.strip().lower() for d in allowed_domains if d.strip()]
        if not domains or any("/" in d or d in ("*", "*.") for d in domains):
            raise ValidationFailed("list domains such as portal.example.com or *.example.com")
        with self.db.session() as s:
            row = s.scalar(select(BrowserProfile).where(BrowserProfile.org_id == org_id, BrowserProfile.name == name))
            if row is None:
                row = BrowserProfile(id=new_id("prf"), org_id=org_id, name=name, created_by=user_id)
                s.add(row)
            elif set(row.allowed_domains) != set(domains) or not persist_session:
                row.sealed_state = None  # saved cookies do not carry over to a different set of sites
            row.allowed_domains, row.persist_session = domains, persist_session
        return self.profile(org_id, name)

    def profile(self, org_id: str, name: str) -> dict[str, Any]:
        found = next((p for p in self.profiles(org_id) if p["name"] == name), None)
        if found is None:
            raise NotFound(f"no browser profile named '{name}'")
        return found

    def profiles(self, org_id: str) -> list[dict[str, Any]]:
        with self.db.session() as s:
            rows = s.scalars(
                select(BrowserProfile).where(BrowserProfile.org_id == org_id).order_by(BrowserProfile.name)
            )
            return [
                {"name": r.name, "allowed_domains": list(r.allowed_domains), "persist_session": r.persist_session,
                 "signed_in_state": r.sealed_state is not None, "created_at": r.created_at.isoformat()}
                for r in rows
            ]  # fmt: skip

    def delete_profile(self, org_id: str, name: str) -> None:
        with self.db.session() as s:
            row = s.scalar(select(BrowserProfile).where(BrowserProfile.org_id == org_id, BrowserProfile.name == name))
            if row is None:
                raise NotFound(f"no browser profile named '{name}'")
            s.delete(row)

    def _state(self, org_id: str, name: str | None) -> Any:
        with self.db.session() as s:
            row = s.scalar(select(BrowserProfile).where(BrowserProfile.org_id == org_id, BrowserProfile.name == name))
            return self.vault.open(row.sealed_state) if row and row.sealed_state else None

    async def _save_state(self, org_id: str, name: str, session: BrowserSession) -> None:
        state = await session.context.storage_state()
        with self.db.session() as s:
            row = s.scalar(select(BrowserProfile).where(BrowserProfile.org_id == org_id, BrowserProfile.name == name))
            if row:
                row.sealed_state = self.vault.seal(state)


def _covered(domain: str, ceiling: list[str]) -> bool:
    guard = NetworkGuard(ceiling, [])
    return domain in ceiling or guard.host_allowed(domain.removeprefix("*."))


def domain_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()
