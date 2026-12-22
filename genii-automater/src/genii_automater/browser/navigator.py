"""Opening pages and recognising the points where a person has to take over."""

from __future__ import annotations

import re
from typing import Any

from ..core.errors import HumanInterventionRequired, PermissionDenied, TransientError, ValidationFailed
from .interaction import Target, click, enter_text, settle
from .session import BrowserSession

_BARRIER_JS = r"""() => {
 const seen = e => { const r = e.getBoundingClientRect(); return r.width > 0 && r.height > 0 };
 const any = q => [...document.querySelectorAll(q)].some(seen);
 const frames = [...document.querySelectorAll('iframe')].filter(seen).map(f => f.src || '');
 return { captcha: any('.g-recaptcha,.h-captcha,.cf-turnstile,[data-captcha],#captcha,img[src*=captcha i]') ||
     frames.some(s => /recaptcha\/(api2|enterprise)\/(anchor|bframe)|hcaptcha\.com|challenges\.cloudflare\.com|arkoselabs/.test(s)),
  otp: any('input[autocomplete=one-time-code]'), password: any('input[type=password]'),
  text: document.body ? document.body.innerText.slice(0, 3000) : '' } }"""
_CAPTCHA_TEXT = re.compile(
    r"verify (that )?you are (a )?human|i.?m not a robot|unusual traffic|complete the (security|captcha)", re.I
)
_MFA_TEXT = re.compile(
    r"(two|2)[- ](step|factor)|one[- ]time (code|password|passcode)|authenticator app|verification code|security code",
    re.I,
)


async def barrier(session: BrowserSession) -> str | None:
    """'captcha', 'mfa', 'signin' or None. Detected so that work stops there, never to get past it."""
    found = await session.page.evaluate(_BARRIER_JS)
    if found["captcha"] or (_CAPTCHA_TEXT.search(found["text"]) and len(found["text"]) < 1500):
        return "captcha"
    if found["otp"] or (_MFA_TEXT.search(found["text"]) and not found["password"] and len(found["text"]) < 1500):
        return "mfa"
    return "signin" if found["password"] else None


_EXPLAIN = {
    "captcha": "The site is asking for a CAPTCHA. Please complete it yourself",
    "mfa": "The site is asking for a second sign-in factor. Please complete it yourself",
    "signin": "The site is asking for a sign-in",
}


async def require_clear(session: BrowserSession, *, allow: tuple[str, ...] = ()) -> None:
    kind = await barrier(session)
    if kind and kind not in allow:
        shot = await session.screenshot(f"needs-{kind}")
        how = (
            f"sign in with: genii-automater browser signin {session.profile} {session.page.url}"
            if session.profile
            else "use a browser profile that keeps its session, and sign in to it once"
        )
        raise HumanInterventionRequired(
            f"{_EXPLAIN[kind]}, then continue. To do this, {how}", kind=kind, url=session.page.url, screenshot=shot
        )


async def goto(session: BrowserSession, url: str, *, allow: tuple[str, ...] = ()) -> dict[str, Any]:
    """Open a page. Server errors are retryable; blocked hosts, sign-in pages and CAPTCHAs stop the step."""
    session.proxy.guard.check(url, resolve=False)
    before = len(session.proxy.blocked)
    async with session.act("open", value=url):
        try:
            response = await session.page.goto(url, wait_until="domcontentloaded")
        finally:
            if len(session.proxy.blocked) > before and session.page.url.startswith("chrome-error:"):
                raise PermissionDenied(
                    f"the site led to '{session.proxy.blocked[-1]}', which is not on this session's domain allowlist"
                )
        session.last_status = response.status if response else None
        if session.last_status == 403 and response and response.headers.get("x-genii-blocked"):
            raise PermissionDenied(
                f"'{session.proxy.blocked[-1]}' is not on this session's domain allowlist, or is a private address"
            )
        if session.last_status and session.last_status >= 500:
            raise TransientError(f"the site answered with an error ({session.last_status})", url=url)
        if session.last_status and session.last_status >= 400:
            raise ValidationFailed(f"the page could not be opened ({session.last_status})", url=url)
        await settle(session)
    await session.screenshot("page")
    await require_clear(session, allow=allow)
    return {"url": session.page.url, "title": await session.page.title(), "status": session.last_status}


async def sign_in(session: BrowserSession, url: str, username: str, password: str) -> dict[str, Any]:
    """Sign in to an authorised account with stored credentials. A second factor or CAPTCHA goes to the user."""
    await goto(session, url, allow=("signin",))
    if await barrier(session) != "signin":
        return {"url": session.page.url, "already_signed_in": True}
    user = await session.page.evaluate("""() => { const p = document.querySelector('input[type=password]'), f = p.form || document;
        const u = f.querySelector('input[autocomplete=username],input[type=email],input[name*=user i],input[type=text]');
        const css = e => e.id ? '[id="' + CSS.escape(e.id) + '"]' : '[name="' + e.name + '"]'; return [u && css(u), css(p)] }""")  # fmt: skip
    if user[0]:
        await enter_text(session, Target(css=user[0]), username)
    await enter_text(session, Target(css=user[1]), password, secret=True)
    button = Target(
        css='form:has(input[type="password"]) button, form:has(input[type="password"]) input[type="submit"]'
    )
    await click(session, button, allow_commit=True)  # signing in to the user's own authorised account
    await require_clear(session, allow=("signin",))
    if await barrier(session) == "signin":
        raise ValidationFailed("the site did not accept the stored username and password", url=session.page.url)
    await session.screenshot("signed-in")
    return {"url": session.page.url, "already_signed_in": False}
