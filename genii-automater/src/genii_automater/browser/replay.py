"""Repeating a recorded session, for diagnosis and for turning a demonstration into steps."""

from __future__ import annotations

from typing import Any

from ..core.errors import GeniiError
from .interaction import Target, choose, click, enter_text, set_checked
from .navigator import goto
from .session import Action, BrowserSession


async def replay(
    session: BrowserSession, actions: list[Action], *, values: dict[str, str] | None = None
) -> dict[str, Any]:
    """Repeat a history up to, and never including, a consequential click.

    Hidden values were not recorded, so they are taken from ``values`` by field label.
    """
    done = 0
    for a in actions:
        if a.commit:
            return {
                "replayed": done,
                "stopped": f"before '{(a.target or {}).get('text', a.kind)}', which needs a new approval",
            }
        if not a.ok or a.kind not in ("open", "click", "fill", "select", "check"):
            continue
        target = {k: v for k, v in (a.target or {}).items() if k in Target.model_fields}
        try:
            if a.kind == "open":
                await goto(session, str(a.value), allow=("signin",))
            elif a.kind == "click":
                await click(session, Target(**target))
            elif a.kind == "select":
                await choose(session, Target(**target), str(a.value))
            elif a.kind == "check":
                await set_checked(session, Target(**target), bool(a.value))
            else:
                hidden = a.value == "[hidden]"
                label = str((a.target or {}).get("label") or (a.target or {}).get("css"))
                if hidden and label not in (values or {}):
                    return {"replayed": done, "stopped": f"the value for {label} was not recorded and was not supplied"}
                await enter_text(
                    session, Target(**target), (values or {})[label] if hidden else str(a.value), secret=hidden
                )
        except GeniiError as exc:
            return {"replayed": done, "stopped": f"step {a.n} ({a.kind}) no longer works: {exc.message}"}
        done += 1
    return {"replayed": done, "stopped": ""}
