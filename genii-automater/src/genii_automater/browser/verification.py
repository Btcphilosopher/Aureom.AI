"""Checking that the page is in the state a step claims."""

from __future__ import annotations

import re
from typing import Any

from pydantic import BaseModel, Field

from ..core.errors import NotFound
from .interaction import Target, locate, page_text
from .session import BrowserSession

_ERRORS_JS = r"""() => {
 const seen = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 };
 const text = e => (e.innerText || '').replace(/\s+/g, ' ').trim(); const out = [];
 const label = e => (e.labels && e.labels[0] ? text(e.labels[0]) : e.getAttribute('aria-label') || e.name || '');
 for (const e of document.querySelectorAll('[aria-invalid=true]')) { if (!seen(e) && !(e.labels && e.labels[0] && seen(e.labels[0]))) continue;
   const ids = ((e.getAttribute('aria-errormessage') || '') + ' ' + (e.getAttribute('aria-describedby') || '')).split(/\s+/);
   const m = ids.map(i => i && document.getElementById(i)).filter(x => x && seen(x)).map(text).filter(Boolean).pop() || 'not accepted';
   out.push({field: e.name || e.id || '', label: label(e), message: m}) }
 if (!out.length) for (const e of document.querySelectorAll('.error,.field-error,.invalid-feedback,.help-block.error,[role=alert]')) {
   const t = text(e); if (seen(e) && t && t.length < 400) out.push({field: '', label: '', message: t}) }
 for (const e of document.querySelectorAll('input,select,textarea')) if (e.willValidate && !e.validity.valid && seen(e) && e.value && !['checkbox', 'radio'].includes(e.type))
   if (!out.some(o => o.field === e.name)) out.push({field: e.name || '', label: label(e), message: e.validationMessage});
 return out }"""


async def validation_errors(session: BrowserSession) -> list[dict[str, str]]:
    """Error messages the page is showing, tied to their fields where the page says which."""
    out: list[dict[str, str]] = []
    for frame in session.page.frames:
        out.extend(await frame.evaluate(_ERRORS_JS))
    return out


class Expectation(BaseModel):
    """A completion condition. Every condition given must hold."""

    url_contains: str | None = None
    text: str | None = None
    element: Target | None = None
    no_errors: bool = Field(False, description="No validation message is visible")


async def verify(session: BrowserSession, expected: Expectation) -> dict[str, Any]:
    checks: list[dict[str, Any]] = []
    if expected.url_contains:
        checks.append(
            {"check": f"address contains '{expected.url_contains}'", "ok": expected.url_contains in session.page.url}
        )
    if expected.text:
        body = re.sub(r"\s+", " ", await page_text(session, 200_000)).lower()
        checks.append(
            {"check": f"page shows '{expected.text}'", "ok": re.sub(r"\s+", " ", expected.text).lower() in body}
        )
    if expected.element:
        try:
            await locate(session, expected.element)
            found = True
        except NotFound:
            found = False
        checks.append({"check": f"element {expected.element.describe()} is visible", "ok": found})
    if expected.no_errors:
        errors = await validation_errors(session)
        checks.append({"check": "no validation messages", "ok": not errors, "found": errors})
    return {"ok": bool(checks) and all(c["ok"] for c in checks), "checks": checks, "url": session.page.url}
