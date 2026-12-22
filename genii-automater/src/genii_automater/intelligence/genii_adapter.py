"""Connects GENII AUTOMATER to the other GENII systems.

Subsystems use the contract GENII Terminal defines: a name, ``status()``, and ``invoke(operation,
payload)`` over HTTP or a child process. Each may be served by a connected system, by an installed
package, or by a small built-in. A subsystem with none of these reports that it is not connected.

Only names, labels and descriptions are passed to a connected system, never document contents or values.
"""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Self
from urllib.parse import urlsplit

import httpx
from pydantic import BaseModel, Field, model_validator

from ..core.errors import GeniiError, NotConfigured, TransientError

SUBSYSTEMS: dict[str, str] = {
    "neural_mesh": "GENII Neural Mesh",
    "neural_intelligence": "GENII Neural Intelligence Layer",
    "creative_engine": "GENII Creative Engine",
    "memory": "GENII Memory",
    "curiosity": "GENII Curiosity Engine",
    "association": "GENII Association Engine",
    "reasoning": "GENII Reasoning Engine",
    "agent_os": "GENII Agent OS",
    "model_router": "GENII Model Router",
    "data_foundry": "GENII Data Foundry",
}
#: What automations ask a connected GENII platform for.
_USED = ("neural_mesh", "memory", "reasoning")
_PLATFORM_TOKEN = "GENII_PLATFORM_TOKEN"  # noqa: S105 - a variable name
_LOOPBACK = ("127.0.0.1", "localhost", "::1")
#: Environment variables a child process may see. Credentials of this process are not among them.
_ENV = ("PATH", "HOME", "LANG", "LC_ALL", "TMPDIR", "JULIA_DEPOT_PATH", "JULIA_PROJECT")

Operation = Callable[[dict[str, Any]], Awaitable[Any]]


class SubsystemConnection(BaseModel):
    kind: Literal["http", "process"]
    url: str | None = None
    #: Name of the environment variable that holds the bearer token.
    token_env: str | None = None
    command: list[str] = Field(default_factory=list)
    timeout_seconds: float = Field(30.0, gt=0, le=600)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if self.kind == "http" and not self.url:
            raise ValueError("an http connection needs a url")
        if self.kind == "process" and not self.command:
            raise ValueError("a process connection needs a command")
        return self


class HttpSubsystem:
    implementation = "http"

    def __init__(self, c: SubsystemConnection) -> None:
        self.c = c

    async def invoke(self, operation: str, payload: dict[str, Any]) -> Any:
        return await self._send("POST", {"operation": operation, "payload": payload})

    async def catalogue(self) -> Any:
        return await self._send("GET", None)

    async def _send(self, method: str, content: dict[str, Any] | None) -> Any:
        assert self.c.url
        local = urlsplit(self.c.url).hostname in _LOOPBACK
        headers = {}
        if self.c.token_env:
            token = os.environ.get(self.c.token_env)
            if not token:
                raise NotConfigured(f"{self.c.token_env} is not set")
            if not local and not self.c.url.startswith("https://"):
                raise NotConfigured("a token is only sent over https")
            headers["Authorization"] = f"Bearer {token}"
        try:
            async with httpx.AsyncClient(
                timeout=self.c.timeout_seconds, headers=headers, trust_env=not local
            ) as client:
                r = await client.request(method, self.c.url, json=content)
            r.raise_for_status()
            body = r.json()
        except httpx.HTTPStatusError as exc:
            raise GeniiError(f"{self.c.url} answered {exc.response.status_code}: {exc.response.text[:200]}") from exc
        except (httpx.HTTPError, ValueError) as exc:
            raise TransientError(f"{self.c.url} did not answer: {type(exc).__name__}") from exc
        return body["result"] if isinstance(body, dict) and set(body) == {"result"} else body


class ProcessSubsystem:
    implementation = "process"

    def __init__(self, c: SubsystemConnection) -> None:
        self.c = c

    async def invoke(self, operation: str, payload: dict[str, Any]) -> Any:
        """One JSON line in; the last line of output is ``{"ok": true, "result": ...}``."""
        try:
            p = await asyncio.create_subprocess_exec(
                *self.c.command, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                env={k: v for k, v in os.environ.items() if k in _ENV},
            )  # fmt: skip
        except OSError as exc:
            raise NotConfigured(f"{self.c.command[0]} could not be started: {exc.strerror}") from exc
        try:
            request = json.dumps({"operation": operation, "payload": payload}) + "\n"
            out, err = await asyncio.wait_for(p.communicate(request.encode()), self.c.timeout_seconds)
        except TimeoutError:
            p.kill()
            await p.wait()
            raise TransientError(f"{self.c.command[0]} did not answer in {self.c.timeout_seconds:g} s") from None
        try:
            reply = json.loads(out.decode("utf-8", "replace").strip().splitlines()[-1])
            ok = reply["ok"]
        except (IndexError, ValueError, KeyError, TypeError):
            raise GeniiError(
                f"{self.c.command[0]} gave no valid reply: {err.decode('utf-8', 'replace').strip()[-300:]}"
            ) from None
        if not ok:
            raise GeniiError(f"{self.c.command[0]}: {reply.get('error', 'unknown error')}")
        return reply.get("result")


class BuiltIn:
    def __init__(self, detail: str, operations: dict[str, Operation], implementation: str = "built-in") -> None:
        self.detail, self.operations, self.implementation = detail, operations, implementation

    async def invoke(self, operation: str, payload: dict[str, Any]) -> Any:
        if operation not in self.operations:
            raise GeniiError(f"unknown operation '{operation}'; available: {', '.join(self.operations)}")
        return await self.operations[operation](payload)


def neural_mesh_installed() -> bool:
    """The GENII Neural Mesh package is importable as ``genii`` (not merely something else of that name)."""
    try:
        return (
            importlib.util.find_spec("genii") is not None and importlib.util.find_spec("genii.propagation") is not None
        )
    except (ImportError, ValueError):
        return False


def mesh_scores(query: str, texts: list[str]) -> list[float]:
    """Activation each text receives when the query is put through a mesh that holds the texts."""
    from genii import GeniiSystem  # type: ignore[import-not-found]

    system = GeniiSystem()
    ids = system.ingest([{"text": t, "id": f"t{i}"} for i, t in enumerate(texts)])
    activation = {c.id: float(c.activation) for c in system.process(query).recalled[0]}
    return [activation.get(i, 0.0) for i in ids]


class GeniiIntelligence:
    def __init__(self, connections: dict[str, SubsystemConnection], platform_url: str | None = None) -> None:
        self._parts: dict[str, Any] = {}
        self._platform = platform_url.rstrip("/") if platform_url else ""
        if neural_mesh_installed():

            async def score(p: dict[str, Any]) -> Any:
                return await asyncio.to_thread(mesh_scores, p["query"], p["texts"])

            self._parts["neural_mesh"] = BuiltIn(
                "GENII Neural Mesh package, in this process", {"score": score}, "package"
            )
        for name in _USED if platform_url else ():
            c = SubsystemConnection(kind="http", url=f"{self._platform}/subsystems/{name}", token_env=_PLATFORM_TOKEN)
            self._parts[name] = HttpSubsystem(c)
        for name, c in connections.items():
            if name not in SUBSYSTEMS:
                raise NotConfigured(f"unknown GENII subsystem '{name}'; known: {', '.join(SUBSYSTEMS)}")
            self._parts[name] = HttpSubsystem(c) if c.kind == "http" else ProcessSubsystem(c)

    def add_builtin(self, name: str, detail: str, operations: dict[str, Operation]) -> None:
        """Provide a subsystem from this package unless a connected one already does."""
        self._parts.setdefault(name, BuiltIn(detail, operations))

    def connected(self, name: str) -> bool:
        """Served by another GENII system rather than by this package."""
        part = self._parts.get(name)
        return part is not None and part.implementation != "built-in"

    async def invoke(self, name: str, operation: str, payload: dict[str, Any]) -> Any:
        if name not in self._parts:
            raise NotConfigured(f"{SUBSYSTEMS.get(name, name)} is not connected")
        return await self._parts[name].invoke(operation, payload)

    async def _offered(self) -> dict[str, dict[str, Any]]:
        """What the connected platform says about its own subsystems."""
        if not self._platform:
            return {}
        c = SubsystemConnection(kind="http", url=f"{self._platform}/subsystems", token_env=_PLATFORM_TOKEN)
        try:
            return {s["name"]: s for s in await HttpSubsystem(c).catalogue()}
        except (GeniiError, KeyError, TypeError):
            return {}

    async def statuses(self) -> list[dict[str, Any]]:
        offered = await self._offered()

        async def one(name: str, title: str) -> dict[str, Any]:
            part = self._parts.get(name)
            base = {"name": name, "title": title, "implementation": part.implementation if part else "none"}
            there = offered.get(name)
            if part is None:
                note = (
                    "offered by the connected GENII platform; automations do not use it" if there else "not connected"
                )
                return {**base, "connected": False, "detail": note}
            if there and isinstance(part, HttpSubsystem) and (part.c.url or "").startswith(f"{self._platform}/"):
                return {**base, "connected": bool(there.get("connected")), "detail": str(there.get("detail", ""))}
            if isinstance(part, BuiltIn):
                return {**base, "connected": True, "detail": part.detail}
            try:
                await part.invoke("status", {})
            except TransientError as exc:
                return {**base, "connected": False, "detail": exc.message}
            except NotConfigured as exc:
                return {**base, "connected": False, "detail": exc.message}
            except GeniiError as exc:
                # The system answered, even if it does not offer 'status' as an operation.
                refused = (
                    " 401" in exc.message
                    or " 403" in exc.message
                    or " 404" in exc.message
                    or "no valid reply" in exc.message
                )
                return {**base, "connected": not refused, "detail": exc.message if refused else "answering"}
            return {**base, "connected": True, "detail": "answering"}

        return list(await asyncio.gather(*(one(n, t) for n, t in SUBSYSTEMS.items())))

    async def rank(self, query: str, texts: list[str]) -> list[float] | None:
        """Relevance scores from a connected Neural Mesh, or None when there is none or it fails."""
        if not texts or "neural_mesh" not in self._parts:
            return None
        try:
            scores = await self.invoke("neural_mesh", "score", {"query": query, "texts": texts})
            return [float(s) for s in scores] if len(scores) == len(texts) else None
        except (GeniiError, TypeError, ValueError):
            return None

    async def share(self, text: str) -> None:
        """Offer one description to a connected GENII Memory. Its absence never affects a run."""
        if self.connected("memory"):
            try:
                await self.invoke("memory", "store", {"text": text, "kind": "automation"})
            except GeniiError:
                return
