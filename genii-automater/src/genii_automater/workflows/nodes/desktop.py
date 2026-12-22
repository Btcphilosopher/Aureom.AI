"""Desktop applications, in a private virtual display."""

from __future__ import annotations

import asyncio
import re
from typing import Any

from pydantic import Field, field_validator

from ...core.errors import NotConfigured
from ...desktop.controller import availability, create_backend
from ...desktop.interaction import DesktopAction, DesktopSession
from ...security.permissions import Level, Scope
from .base import Check, Node, NodeResult, Params, StepContext, register

_PLAIN_FLAG = re.compile(r"^--?[a-z][\w-]*$", re.I)


class DesktopParams(Params):
    actions: list[DesktopAction] = Field(min_length=1)
    #: Files that must exist in the output folder afterwards.
    produces: list[str] = Field(default_factory=list, description="File names the steps save, checked afterwards")

    @field_validator("actions")
    @classmethod
    def _plain_arguments(cls, actions: list[DesktopAction]) -> list[DesktopAction]:
        """Arguments may open workspace files or set simple switches; anything else could run code."""
        for a in actions:
            for arg in a.args:
                if not (arg.startswith("file:") or _PLAIN_FLAG.match(arg)):
                    raise ValueError(
                        f"'{arg}' is not allowed when opening an application; use file:NAME or a plain switch"
                    )
        return actions


class _Desktop(Node[DesktopParams]):
    category, application = "Desktop", "Desktop"
    params = DesktopParams
    idempotent = False
    timeout = 900
    typical_seconds = 40
    outputs = {"screenshots": "Pictures", "files": "Files produced", "clipboard": "Text copied"}

    async def preview(self, p: DesktopParams, ctx: StepContext) -> dict[str, Any]:
        return {
            "actions": [a.describe() for a in p.actions],
            "where": "a private virtual display",
            "produces": p.produces,
        }

    async def run(self, p: DesktopParams, ctx: StepContext) -> NodeResult:
        ok, why = availability(ctx.runtime.settings)
        if not ok:
            raise NotConfigured(f"desktop automation is not available: {why}")
        folder = ctx.outdir / "desktop"
        folder.mkdir(parents=True, exist_ok=True)

        def path(value: str) -> Any:
            return ctx.workspace.resolve(ctx.rel(folder / value) if "/" not in value else value, must_exist=False)

        def work() -> dict[str, Any]:
            backend = create_backend(ctx.runtime.settings)
            backend.start()
            try:
                return DesktopSession(backend, folder, folder, resolve=path).run(
                    p.actions, allow_commit=self.level == Level.COMMIT
                )
            finally:
                backend.stop()

        out = await asyncio.to_thread(work)
        out["screenshots"] = [ctx.rel(s) for s in out.get("screenshots", [])]
        return NodeResult({**out, "files": [ctx.rel(folder / f) for f in p.produces if (folder / f).exists()]})

    async def verify(self, p: DesktopParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        return [Check(f"{f} was saved", (ctx.outdir / "desktop" / f).is_file()) for f in p.produces]


@register
class DesktopActionNode(_Desktop):
    type, title = "desktop.action", "Desktop action"
    description = "Works in an allowed desktop application: open, type, choose from menus, save. Consequential buttons are refused"
    level, scopes = Level.MODIFY, (Scope.DESKTOP,)


@register
class DesktopCommit(_Desktop):
    type, title = "desktop.commit", "Desktop commitment"
    description = "The same, including buttons such as Send or Pay, always after approval"
    level, scopes = Level.COMMIT, (Scope.DESKTOP, Scope.BROWSER_COMMIT)
