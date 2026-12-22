"""HTTP access shared by API connectors: allowlisted hosts, credentials, clear failure semantics."""

from __future__ import annotations

import time
from typing import Any, Literal, Self
from urllib.parse import urlsplit

import httpx
from pydantic import Field, model_validator

from ..core.errors import NotConfigured, NotFound, OutcomeUnknown, PermissionDenied, TransientError, ValidationFailed
from ..security.isolation import NetworkGuard
from .base import Model, RateLimit

SAFE = ("GET", "HEAD")


class Auth(Model):
    """How requests are authenticated. Credentials are given as ``secret://name`` references."""

    type: Literal["none", "bearer", "api_key", "basic", "oauth2"] = "none"
    token: str = ""
    header: str = "X-Api-Key"
    username: str = ""
    password: str = ""
    token_url: str = ""
    client_id: str = ""
    client_secret: str = ""
    refresh_token: str = ""
    scope: str = ""

    @model_validator(mode="after")
    def _complete(self) -> Self:
        need = {
            "bearer": ["token"],
            "api_key": ["token"],
            "basic": ["username", "password"],
            "oauth2": ["token_url", "client_id"],
        }
        missing = [n for n in need.get(self.type, []) if not getattr(self, n)]
        if missing:
            raise ValueError(f"{self.type} authentication needs {', '.join(missing)}")
        return self


class HttpClient:
    def __init__(
        self, base_url: str, auth: Auth, allowed_private: list[str], limit: RateLimit, *, transport: Any = None, timeout: float = 30,
        other_hosts: tuple[str, ...] = (),
    ) -> None:  # fmt: skip
        self.base, self.auth, self.limit = base_url.rstrip("/"), auth, limit
        hosts = [urlsplit(u).hostname or "" for u in (base_url, auth.token_url) if u] + list(other_hosts)
        self.guard = NetworkGuard(hosts, allowed_private)
        # Redirects are not followed: they could carry credentials to a host nobody approved.
        self._http = httpx.AsyncClient(timeout=timeout, follow_redirects=False, transport=transport)
        self._resolve = transport is None
        self._token, self._expires = "", 0.0

    async def request(
        self, method: str, path: str, *, params: dict[str, Any] | None = None, json: Any = None, content: bytes | None = None,
        headers: dict[str, str] | None = None, anonymous: bool = False,
    ) -> httpx.Response:  # fmt: skip
        method = method.upper()
        url = path if path.startswith("http") else f"{self.base}/{path.lstrip('/')}"
        self.guard.check(url, resolve=self._resolve)
        await self.limit.wait()
        sent = {**(headers or {}), **({} if anonymous else await self._credentials())}
        auth = (
            httpx.BasicAuth(self.auth.username, self.auth.password)
            if self.auth.type == "basic" and not anonymous
            else None
        )
        try:
            r = await self._http.request(
                method, url, params=params, json=json, content=content, headers=sent, auth=auth
            )
        except (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout) as exc:
            raise TransientError(f"could not reach {urlsplit(url).hostname}: {exc}") from exc
        except httpx.HTTPError as exc:
            if method in SAFE:
                raise TransientError(f"{urlsplit(url).hostname} did not answer: {type(exc).__name__}") from exc
            raise OutcomeUnknown(
                f"the request was sent but {urlsplit(url).hostname} did not answer ({type(exc).__name__})"
            ) from exc
        return self._checked(r, method)

    def _checked(self, r: httpx.Response, method: str) -> httpx.Response:
        if r.is_success:
            return r
        host = r.request.url.host
        detail = r.text[:500]
        if r.status_code == 429:
            raise TransientError(f"{host} asked for fewer requests", retry_after=r.headers.get("retry-after"))
        if r.status_code >= 500:
            if method in SAFE:
                raise TransientError(f"{host} had an internal error ({r.status_code})")
            raise OutcomeUnknown(
                f"{host} had an internal error ({r.status_code}) while handling the request", response=detail
            )
        if r.status_code in (401, 403):
            raise PermissionDenied(
                f"{host} refused the credentials or the permission ({r.status_code})", response=detail
            )
        if r.status_code == 404:
            raise NotFound(f"{host} has no such record", response=detail)
        if r.is_redirect:
            raise ValidationFailed(
                f"{host} redirected the request to {r.headers.get('location', '')}, which is not followed"
            )
        raise ValidationFailed(f"{host} did not accept the request ({r.status_code}): {detail}", status=r.status_code)

    async def _credentials(self) -> dict[str, str]:
        a = self.auth
        if a.type == "bearer":
            return {"Authorization": f"Bearer {a.token}"}
        if a.type == "api_key":
            return {a.header: a.token}
        if a.type == "oauth2":
            if time.monotonic() > self._expires:
                await self._refresh()
            return {"Authorization": f"Bearer {self._token}"}
        return {}

    async def _refresh(self) -> None:
        a = self.auth
        self.guard.check(a.token_url, resolve=self._resolve)
        form = {"client_id": a.client_id, "client_secret": a.client_secret, "scope": a.scope}
        form |= {"grant_type": "refresh_token", "refresh_token": a.refresh_token} if a.refresh_token else {"grant_type": "client_credentials"}  # fmt: skip
        try:
            r = await self._http.post(a.token_url, data={k: v for k, v in form.items() if v})
        except httpx.HTTPError as exc:
            raise TransientError(f"could not reach the sign-in service: {type(exc).__name__}") from exc
        if not r.is_success:
            raise NotConfigured(
                f"the sign-in service refused the stored credentials ({r.status_code}); connect the account again"
            )
        body = r.json()
        self._token = str(body["access_token"])
        self._expires = time.monotonic() + max(int(body.get("expires_in", 3600)) - 60, 30)

    async def close(self) -> None:
        await self._http.aclose()


class HttpConfig(Model):
    base_url: str = Field(pattern=r"^https?://")
    auth: Auth = Field(default_factory=Auth)

    @model_validator(mode="after")
    def _secure(self) -> Self:
        host = urlsplit(self.base_url).hostname or ""
        if (
            self.base_url.startswith("http://")
            and self.auth.type != "none"
            and host not in ("127.0.0.1", "localhost", "::1")
        ):
            raise ValueError("credentials are only sent over https")
        return self
