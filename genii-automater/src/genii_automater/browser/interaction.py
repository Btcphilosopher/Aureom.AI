"""Finding and operating controls the way a person would: by label, role and visible text."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal

from playwright.async_api import Frame, Locator
from pydantic import BaseModel, Field, model_validator

from ..core.errors import NotFound, PermissionDenied, ValidationFailed, VerificationFailed
from ..documents.ocr import ocr_available, ocr_words
from ..forms.adapt import truthy
from ..forms.schemas import FieldType, FormField
from ..security.commitment import COMMIT, NAVIGATE
from .session import BrowserSession


class Target(BaseModel):
    """How to find a control. The first strategy that matches exactly one visible element is used."""

    label: str | None = None
    role: str | None = None
    name: str | None = Field(None, description="Accessible name, used with role")
    text: str | None = None
    placeholder: str | None = None
    css: str | None = Field(None, description="Last resort; breaks most easily when a site changes")
    visual: str | None = Field(None, description="Text to find in the rendered image when the page has no elements")

    @model_validator(mode="after")
    def _something(self) -> Target:
        if not any((self.label, self.role, self.text, self.placeholder, self.css, self.visual)):
            raise ValueError("a target needs a label, role, text, placeholder, css or visual description")
        return self

    def describe(self) -> dict[str, Any]:
        return self.model_dump(exclude_none=True)


def _strategies(root: Any, t: Target) -> list[tuple[str, Locator]]:
    out: list[tuple[str, Locator]] = []
    if t.label:
        out += [("label", root.get_by_label(t.label, exact=True)), ("label", root.get_by_label(t.label))]
    if t.role:
        out.append(("role", root.get_by_role(t.role, name=t.name, exact=True) if t.name else root.get_by_role(t.role)))
        if t.name:
            out.append(("role", root.get_by_role(t.role, name=t.name)))
    if t.placeholder:
        out.append(("placeholder", root.get_by_placeholder(t.placeholder)))
    if t.text:
        for role in ("button", "link", "menuitem", "tab"):
            out.append((role, root.get_by_role(role, name=t.text, exact=True)))
        out += [("text", root.get_by_text(t.text, exact=True)), ("text", root.get_by_text(t.text))]
    if t.css:
        out.append(("css", root.locator(t.css)))
    return out


async def locate(session: BrowserSession, target: Target) -> tuple[Locator, str]:
    """A single visible match, waiting for the page to produce one. Ambiguity is an error, not a guess."""
    ambiguous = 0
    deadline = session.timeout_ms / 1000
    waited = 0.0
    while True:
        for frame in session.page.frames:
            for how, locator in _strategies(frame, target):
                visible = locator.filter(visible=True)
                count = await visible.count()
                if count == 1:
                    return visible, how
                ambiguous = max(ambiguous, count)
        if ambiguous > 1 and waited >= 1:
            raise ValidationFailed(f"{ambiguous} elements match {target.describe()}; the target must be more specific")
        if waited >= deadline:
            raise NotFound(f"nothing on the page matches {target.describe()}", url=session.page.url)
        await session.page.wait_for_timeout(150)
        waited += 0.15


# --- what a click would do -----------------------------------------------------------------------

_DESCRIBE_JS = """el => { const c = el.closest('button,input,a,[role=button]') || el; const f = c.form || c.closest('form');
 return {tag: c.tagName.toLowerCase(), type: (c.getAttribute('type') || (c.tagName === 'BUTTON' ? 'submit' : '')).toLowerCase(),
  text: (c.innerText || c.value || c.getAttribute('aria-label') || '').trim(), method: f ? (f.getAttribute('method') || 'get').toLowerCase() : null}}"""


def is_commit(control: dict[str, Any]) -> bool:
    """True when operating this control may create a commitment or change records.

    Wording decides first; an unfamiliar button that posts a form counts as a commit.
    """
    text = control.get("text") or ""
    if NAVIGATE.search(text):
        return False
    if COMMIT.search(text):
        return True
    return bool(control.get("type") in ("submit", "image") and control.get("method") == "post")


async def click(session: BrowserSession, target: Target, *, allow_commit: bool = False) -> dict[str, Any]:
    """Click a control. Consequential buttons are refused unless the caller holds an approval for them."""
    if target.visual and not any((target.label, target.role, target.text, target.placeholder, target.css)):
        return await click_visual(session, target.visual, allow_commit=allow_commit)
    async with session.act("click", target.describe()) as action:
        locator, action.located_by = await locate(session, target)
        control = await locator.evaluate(_DESCRIBE_JS)
        action.commit = is_commit(control)
        if action.commit and not allow_commit:
            raise PermissionDenied(
                f"'{control['text'] or 'this button'}' would submit or change something, which needs a Level 4 step"
            )
        before = len(session.proxy.blocked)
        await locator.click()
        await settle(session)
        session.refuse_if_blocked(before)
        return {"text": control["text"], "commit": action.commit, "url": session.page.url}


async def click_visual(session: BrowserSession, text: str, *, allow_commit: bool = False) -> dict[str, Any]:
    """For screens drawn as an image: read the screenshot, find the words, click where they are."""
    if not ocr_available():
        raise NotFound("the page has no matching element and OCR is not installed")
    async with session.act("click_visual", {"visual": text}) as action:
        # There is no markup to say what an image of a button does, so only plain navigation words pass.
        action.commit = not NAVIGATE.search(text)
        if action.commit and not allow_commit:
            raise PermissionDenied(f"'{text}' would submit or change something, which needs a Level 4 step")
        x, y = await find_text_on_screen(session, text)
        action.located_by = "visual"
        await session.page.mouse.click(x, y)
        await settle(session)
        return {"text": text, "x": round(x), "y": round(y), "url": session.page.url}


async def find_text_on_screen(session: BrowserSession, text: str) -> tuple[float, float]:
    import asyncio
    import io

    from PIL import Image

    image = Image.open(io.BytesIO(await session.page.screenshot(animations="disabled"))).convert("RGB")
    words, _ = await asyncio.to_thread(ocr_words, image.resize((image.width * 2, image.height * 2)), scale=2.0, psm=11)
    wanted = [w for w in re.findall(r"\w+", text.lower())]
    clean = [re.sub(r"\W", "", w.text.lower()) for w in words]
    hits = [words[i : i + len(wanted)] for i in range(len(words)) if clean[i : i + len(wanted)] == wanted]
    if len(hits) != 1:
        problem = "was not found" if not hits else f"appears {len(hits)} times"
        raise NotFound(f"the text '{text}' {problem} on the rendered page")
    span = hits[0]
    return (span[0].x0 + span[-1].x1) / 2, (min(w.y0 for w in span) + max(w.y1 for w in span)) / 2


async def settle(session: BrowserSession, quiet_ms: int = 1500) -> None:
    """Let navigation and requests triggered by the last action finish."""
    from playwright.async_api import TimeoutError as PlaywrightTimeout

    page = session.page
    await page.wait_for_load_state("domcontentloaded")
    try:
        await page.wait_for_load_state("networkidle", timeout=quiet_ms)
    except PlaywrightTimeout:
        pass  # pages that poll never go idle; later steps wait for the element they need


# --- text entry ----------------------------------------------------------------------------------


async def enter_text(session: BrowserSession, target: Target, value: str, *, secret: bool = False) -> str:
    shown = "[hidden]" if secret else value
    async with session.act("fill", target.describe(), shown) as action:
        locator, action.located_by = await locate(session, target)
        await locator.fill(value)
        found = await locator.input_value()
        if found != value:
            raise VerificationFailed(f"the page holds {'a different value' if secret else repr(found)} after typing")
        return shown


async def choose(session: BrowserSession, target: Target, option: str) -> str:
    async with session.act("select", target.describe(), option) as action:
        locator, action.located_by = await locate(session, target)
        if await locator.evaluate("e => e.tagName") == "SELECT":
            labels = [str(x).strip() for x in await locator.evaluate("e => [...e.options].map(o => o.label)")]
            if option not in labels:
                raise ValidationFailed(f"'{option}' is not one of the choices: {', '.join(labels[:15])}")
            await locator.select_option(label=option)
        else:
            await locator.click()
            await session.page.get_by_role("option", name=option, exact=True).click()
        return option


async def set_checked(session: BrowserSession, target: Target, checked: bool) -> bool:
    async with session.act("check", target.describe(), checked) as action:
        locator, action.located_by = await locate(session, target)
        await locator.set_checked(checked)
        return checked


async def upload(session: BrowserSession, target: Target, path: Path) -> str:
    async with session.act("upload", target.describe(), path.name) as action:
        locator, action.located_by = await locate(session, target)
        await locator.set_input_files(str(path))
        names = await locator.evaluate("e => [...(e.files || [])].map(f => f.name)")
        if names != [path.name]:
            raise VerificationFailed(f"the page did not take the file {path.name}")
        return path.name


async def download(session: BrowserSession, target: Target) -> Path:
    async with session.act("download", target.describe()) as action:
        locator, action.located_by = await locate(session, target)
        async with session.page.expect_download() as pending:
            await locator.click()
        item = await pending.value
        path = session.download_path(item.suggested_filename)
        await item.save_as(str(path))
        if not path.stat().st_size:
            raise VerificationFailed(f"the download '{path.name}' is empty")
        session.downloads.append(str(path))
        action.value = path.name
        return path


# --- reading -------------------------------------------------------------------------------------

_TABLES_JS = """() => [...document.querySelectorAll('table')].filter(t => t.offsetParent !== null).map(t => ({
 caption: (t.caption ? t.caption.innerText : '').trim(),
 rows: [...t.rows].map(r => [...r.cells].map(c => c.innerText.trim())), header: !!t.querySelector('thead th, tr:first-child th')}))"""


async def extract_tables(session: BrowserSession) -> list[dict[str, Any]]:
    async with session.act("extract_tables"):
        out = []
        for frame in session.page.frames:
            for table in await frame.evaluate(_TABLES_JS):
                rows = [r for r in table["rows"] if any(r)]
                if rows:
                    out.append({"caption": table["caption"], "header": rows[0] if table["header"] else [],
                                "rows": rows[1:] if table["header"] else rows})  # fmt: skip
        return out


async def extract_paginated_table(
    session: BrowserSession, next_target: Target, *, max_pages: int = 50
) -> dict[str, Any]:
    """The first table across numbered pages, following a 'next' link until it disappears."""
    header: list[str] = []
    rows: list[list[str]] = []
    pages = 0
    seen: set[str] = set()
    while pages < max_pages:
        tables = await extract_tables(session)
        if not tables:
            raise NotFound("there is no table on this page", url=session.page.url)
        fingerprint = repr(tables[0]["rows"])
        if fingerprint in seen:
            break
        seen.add(fingerprint)
        header = header or tables[0]["header"]
        rows.extend(tables[0]["rows"])
        pages += 1
        candidates = [loc.filter(visible=True) for _, loc in _strategies(session.page, next_target)]
        if not any([await c.count() for c in candidates]):
            break
        await click(session, next_target)
    return {"header": header, "rows": rows, "pages": pages}


async def page_text(session: BrowserSession, limit: int = 20_000) -> str:
    return str(await session.page.evaluate("() => document.body ? document.body.innerText : ''"))[:limit]


# --- forms ---------------------------------------------------------------------------------------

INSPECT_JS = r"""() => {
 const all = []; const walk = r => { for (const e of r.querySelectorAll('*')) {
   if (e.matches('input,select,textarea,[role=combobox]:not(input):not(select)')) all.push(e); if (e.shadowRoot) walk(e.shadowRoot) } };
 walk(document);
 const text = e => (e ? (e.innerText || e.textContent) : '').replace(/\s+/g, ' ').trim();
 const own = l => { const c = l.cloneNode(true); c.querySelectorAll('select,textarea,input').forEach(x => x.remove()); return text(c) };
 const ids = (e, a) => (e.getAttribute(a) || '').split(/\s+/).filter(Boolean).map(i => document.getElementById(i)).filter(Boolean);
 const visible = e => { const target = ['radio','checkbox','file'].includes(e.type) && e.labels && e.labels[0] ? e.labels[0] : e;
   const s = getComputedStyle(target), b = target.getBoundingClientRect(); return s.visibility !== 'hidden' && s.display !== 'none' && b.width > 0 && b.height > 0 };
 const label = e => { const by = ids(e, 'aria-labelledby').map(text).join(' '); if (by) return by;
   if (e.getAttribute('aria-label')) return e.getAttribute('aria-label'); if (e.labels && e.labels.length) return own(e.labels[0]);
   let p = e.previousElementSibling; if (p && !p.matches('input,select,textarea') && text(p).length < 120) return text(p);
   const cell = e.closest('td'); if (cell && cell.previousElementSibling) return text(cell.previousElementSibling); return '' };
 const heading = e => { let last = ''; for (const h of document.querySelectorAll('h1,h2,h3,h4,legend')) {
   if (h.compareDocumentPosition(e) & Node.DOCUMENT_POSITION_FOLLOWING) last = text(h) } return last };
 return all.map(e => { const type = e.tagName === 'INPUT' ? (e.type || 'text') : e.tagName === 'DIV' || e.tagName === 'BUTTON' || e.tagName === 'SPAN' ? 'combobox' : e.tagName.toLowerCase();
  const gate = e.closest('[data-show-when]'), group = e.closest('fieldset,[role=radiogroup],[role=group]');
  const shown = visible(e);
  if (['hidden','submit','button','reset','image'].includes(type) || (e.disabled && shown)) return null;
  const errors = [...ids(e, 'aria-errormessage'), ...(e.getAttribute('aria-invalid') === 'true' ? ids(e, 'aria-describedby') : [])];
  const list = type === 'combobox' ? ids(e, 'aria-controls')[0] : null;
  return { type, name: e.getAttribute('name'), id: e.id || null, label: label(e),
   group: group ? text(group.querySelector('legend')) || group.getAttribute('aria-label') || ids(group, 'aria-labelledby').map(text).join(' ') : '',
   section: heading(e), required: e.required || e.getAttribute('aria-required') === 'true', value: type === 'combobox' ? text(e) : e.value, checked: !!e.checked,
   options: e.tagName === 'SELECT' ? [...e.options].filter(o => !o.disabled).map(o => ({value: o.value, label: o.label})) :
     list ? [...list.querySelectorAll('[role=option]')].map(o => ({value: text(o), label: text(o)})) : [],
   pattern: e.getAttribute('pattern'), min: e.getAttribute('min'), max: e.getAttribute('max'), minlength: e.minLength > 0 ? e.minLength : null,
   maxlength: e.maxLength > 0 ? e.maxLength : null, accept: e.getAttribute('accept'), placeholder: e.getAttribute('placeholder') || '',
   readonly: !!e.readOnly, multiple: !!e.multiple, help: ids(e, 'aria-describedby').filter(x => !errors.includes(x)).map(text).join(' '),
   visible: shown, condition: gate ? gate.dataset.showWhen : null } }).filter(Boolean) }"""

BUTTONS_JS = r"""() => [...document.querySelectorAll('button,input[type=submit],input[type=image],[role=button]')].filter(b => {
  const r = b.getBoundingClientRect(); return r.width > 0 && r.height > 0 && !b.disabled }).map(b => { const f = b.form || b.closest('form');
  return { tag: b.tagName.toLowerCase(), type: (b.getAttribute('type') || (b.tagName === 'BUTTON' ? 'submit' : '')).toLowerCase(),
   text: (b.innerText || b.value || b.getAttribute('aria-label') || '').trim(), method: f ? (f.getAttribute('method') || 'get').toLowerCase() : null,
   fields: f ? f.querySelectorAll('input:not([type=hidden]):not([type=submit]),select,textarea').length : 0 } })"""


async def form_frame(session: BrowserSession) -> tuple[Frame, list[dict[str, Any]]]:
    """The frame that holds the form, with its controls."""
    best: tuple[Frame, list[dict[str, Any]]] | None = None
    for frame in session.page.frames:
        raw = await frame.evaluate(INSPECT_JS)
        if raw and (best is None or sum(r["visible"] for r in raw) > sum(r["visible"] for r in best[1])):
            best = (frame, raw)
    if best is None:
        raise NotFound("there is no form on this page", url=session.page.url)
    return best


def _quoted(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


async def _field_locator(frame: Frame, field: FormField) -> tuple[Locator, str]:
    name, ident, label = (field.locator.get(k) for k in ("name", "id", "label"))
    options: list[tuple[str, Locator]] = []
    if label:
        options.append(("label", frame.get_by_label(str(label), exact=True)))
    if ident:
        options.append(("id", frame.locator(f'[id="{_quoted(str(ident))}"]')))
    if name:
        options.append(("name", frame.locator(f'[name="{_quoted(str(name))}"]')))
    if field.placeholder:
        options.append(("placeholder", frame.get_by_placeholder(field.placeholder, exact=True)))
    for how, locator in options:
        if await locator.count() == 1:
            return locator, how
    raise NotFound(f"the field '{field.label}' cannot be found on the page")


def _control(field: FormField) -> str:
    return str(field.locator.get("type") or field.locator.get("kind"))


async def fill_field(session: BrowserSession, frame: Frame, field: FormField, value: Any) -> None:
    """Enter one value using the control's own behaviour, then read it back."""
    control = _control(field)
    label = {"label": field.label, "field": field.name}
    if field.type == FieldType.RADIO or (field.type == FieldType.MULTISELECT and control == "checkbox"):
        chosen = value if isinstance(value, list) else [value]
        for o in field.options:
            if field.type == FieldType.RADIO and o.value not in chosen:
                continue
            async with session.act("check", {"label": o.label, "field": field.name}, o.value in chosen) as action:
                action.located_by = "name"
                name = _quoted(str(field.locator["name"]))
                box = frame.locator(f'input[type="{control}"][name="{name}"][value="{_quoted(o.value)}"]')
                await box.set_checked(o.value in chosen)
        return
    if field.type == FieldType.CHECKBOX:
        async with session.act("check", label, bool(truthy(value))) as action:
            locator, action.located_by = await _field_locator(frame, field)
            await locator.set_checked(bool(truthy(value)))
        return
    if field.type == FieldType.FILE:
        async with session.act("upload", label, Path(str(value)).name) as action:
            locator, action.located_by = await _field_locator(frame, field)
            await locator.set_input_files(str(value))
        return
    if control in ("select", "combobox"):
        shown = next((o.label for o in field.options if o.value == value), value)
        async with session.act("select", label, shown) as action:
            locator, action.located_by = await _field_locator(frame, field)
            if control == "select":
                await locator.select_option(value=value)
            else:
                await locator.click()
                await frame.get_by_role("option", name=str(value), exact=True).click()
        return
    async with session.act("fill", label, value) as action:
        locator, action.located_by = await _field_locator(frame, field)
        await locator.fill(str(value))
        await locator.blur()


async def read_field(frame: Frame, field: FormField) -> Any:
    if field.type == FieldType.RADIO or (field.type == FieldType.MULTISELECT and _control(field) == "checkbox"):
        chosen = await frame.locator(f'input[name="{_quoted(str(field.locator["name"]))}"]:checked').evaluate_all(
            "els => els.map(e => e.value)"
        )
        return chosen if field.type == FieldType.MULTISELECT else (chosen[0] if chosen else None)
    locator, _ = await _field_locator(frame, field)
    if field.type == FieldType.CHECKBOX:
        return await locator.is_checked()
    if field.type == FieldType.FILE:
        return (await locator.evaluate("e => [...(e.files || [])].map(f => f.name)") or [None])[0]
    if _control(field) == "combobox":
        return (await locator.inner_text()).strip()
    if field.type == FieldType.MULTISELECT:
        return await locator.evaluate("e => [...e.selectedOptions].map(o => o.value)")
    return await locator.input_value()


FormStep = Literal["next", "submit", "none"]


async def form_button(frame: Frame) -> tuple[FormStep, str]:
    """The button that moves this form on, and whether pressing it only advances or commits."""
    buttons = [
        b for b in await frame.evaluate(BUTTONS_JS) if b["type"] in ("submit", "button", "image", "") and b["text"]
    ]
    advance = [b for b in buttons if re.match(r"^\s*(save (and|&) )?(next|continue|proceed)\b", b["text"], re.I)]
    if advance:
        return "next", advance[0]["text"]
    commits = sorted((b for b in buttons if is_commit(b)), key=lambda b: -b["fields"])
    return ("submit", commits[0]["text"]) if commits else ("none", "")
