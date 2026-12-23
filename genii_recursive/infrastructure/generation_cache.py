"""Remembers replies, so that two systems asking a model the same thing get the same answer.

The benchmark depends on this: every system starts from the same first attempt, and an experiment can be repeated or
resumed. A run is charged for a remembered reply as if it had been generated.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any

from .model_adapter import GenerationRequest


class GenerationCache:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.hits = 0
        self._replies: dict[str, dict[str, Any]] = {}
        self._pending: dict[str, asyncio.Future[dict[str, Any]]] = {}
        if path and path.exists():
            for line in path.read_text(encoding="utf-8").splitlines():
                try:
                    entry = json.loads(line)
                except ValueError:
                    continue  # a line cut short when an earlier experiment was stopped
                self._replies[entry["key"]] = entry["reply"]
        elif path:
            path.parent.mkdir(parents=True, exist_ok=True)

    @staticmethod
    def key(identity: str, request: GenerationRequest) -> str:
        return hashlib.sha256(f"{identity}\n{request.model_dump_json()}".encode()).hexdigest()

    async def fetch(self, identity: str, request: GenerationRequest, generate: Callable[[], Awaitable[dict[str, Any]]]) -> dict[str, Any]:
        key = self.key(identity, request)
        while key not in self._replies:
            if key in self._pending:
                # Someone else asked the same. If they are stopped before the reply comes, ask again.
                await asyncio.wait({self._pending[key]})
                continue
            self._pending[key] = pending = asyncio.get_running_loop().create_future()
            try:
                reply = await generate()
                self._replies[key] = reply
                if self.path:
                    with self.path.open("a", encoding="utf-8") as file:
                        file.write(json.dumps({"key": key, "reply": reply}) + "\n")
                return reply
            finally:
                del self._pending[key]
                pending.set_result({})
        self.hits += 1
        return self._replies[key]
