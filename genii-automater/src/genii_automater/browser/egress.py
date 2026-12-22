"""A per-session forwarding proxy that enforces the domain allowlist.

Checking URLs before navigating is not enough: redirects, scripts, images and web sockets also reach
out. Every connection the browser opens goes through this proxy, which refuses hosts that are not on
the session's allowlist and connects only to the address it has checked.
"""

from __future__ import annotations

import asyncio
import contextlib
from urllib.parse import urlsplit

from ..security.isolation import NetworkGuard

_BLOCKED = (
    b"HTTP/1.1 403 Forbidden\r\nContent-Type: text/html; charset=utf-8\r\nX-Genii-Blocked: 1\r\nConnection: close\r\n\r\n"
    b"<!doctype html><title>Blocked by GENII</title><h1>Blocked by GENII</h1>"
    b"<p>This address is not on the session's domain allowlist.</p>"
)


class EgressProxy:
    def __init__(self, guard: NetworkGuard, upstream: str | None = None) -> None:
        self.guard = guard
        self.upstream = urlsplit(upstream) if upstream else None
        self.blocked: list[str] = []
        self.allowed: set[str] = set()
        self._server: asyncio.Server | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    async def start(self) -> str:
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        return f"http://127.0.0.1:{self._server.sockets[0].getsockname()[1]}"

    async def stop(self) -> None:
        if self._server:
            self._server.close()
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)

    async def _client(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        task = asyncio.current_task()
        assert task is not None
        self._tasks.add(task)
        try:
            await self._serve(reader, writer)
        except (OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError, ValueError):
            pass
        finally:
            self._tasks.discard(task)
            writer.close()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
        request, *headers = head.decode("latin-1").split("\r\n")[:-2]
        method, target, version = request.split(" ", 2)
        tunnel = method == "CONNECT"
        parts = urlsplit(f"//{target}" if tunnel else target)
        host, port = (parts.hostname or "").lower(), parts.port or (443 if tunnel else 80)

        opened = await self._open(host, port)
        if opened is None:
            self.blocked.append(host)
            writer.write(_BLOCKED)
            await writer.drain()
            return
        self.allowed.add(host)
        up_reader, up_writer = opened
        try:
            if tunnel:
                writer.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
                await writer.drain()
            else:
                path = (parts.path or "/") + (f"?{parts.query}" if parts.query else "")
                upgrade = any(h.lower().startswith("upgrade:") for h in headers)
                kept = [h for h in headers if not h.lower().startswith("proxy-")]
                if not upgrade:
                    # One request per connection: a kept-alive connection could carry a request for another host.
                    kept = [h for h in kept if not h.lower().startswith("connection:")] + ["Connection: close"]
                line = f"{method} {path} {version}"
                up_writer.write("\r\n".join([line, *kept, "", ""]).encode("latin-1"))
                await up_writer.drain()
            await _pipe_both(reader, writer, up_reader, up_writer)
        finally:
            up_writer.close()

    async def _open(self, host: str, port: int) -> tuple[asyncio.StreamReader, asyncio.StreamWriter] | None:
        if self.upstream and self.guard.host_allowed(host) and not self.guard.private_allowed(host, port):
            reader, writer = await asyncio.open_connection(self.upstream.hostname, self.upstream.port or 3128)
            writer.write(f"CONNECT {host}:{port} HTTP/1.1\r\nHost: {host}:{port}\r\n\r\n".encode())
            reply = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), 30)
            if b" 200 " not in reply.split(b"\r\n", 1)[0] + b" ":
                writer.close()
                raise OSError("the upstream proxy refused the connection")
            return reader, writer
        address = await asyncio.to_thread(self.guard.connect_address, host, port)
        return await asyncio.open_connection(*address) if address else None


async def _pipe_both(
    a_reader: asyncio.StreamReader, a_writer: asyncio.StreamWriter,
    b_reader: asyncio.StreamReader, b_writer: asyncio.StreamWriter,
) -> None:  # fmt: skip
    async def pipe(source: asyncio.StreamReader, sink: asyncio.StreamWriter) -> None:
        while data := await source.read(65536):
            sink.write(data)
            await sink.drain()
        with contextlib.suppress(OSError):
            sink.write_eof()

    up = asyncio.create_task(pipe(a_reader, b_writer))
    try:
        await pipe(b_reader, a_writer)  # the response decides when the exchange is over
    finally:
        up.cancel()
        await asyncio.gather(up, return_exceptions=True)
