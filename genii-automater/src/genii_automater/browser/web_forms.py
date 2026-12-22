"""Preparing and submitting live web forms.

``prepare`` fills a form and stops in front of the button that would submit it. ``submit`` runs later,
after a person has approved the exact values: it opens the form afresh, checks that it is still the
form that was approved, enters those values and nothing else, and confirms what the site answered.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from playwright.async_api import Error as PlaywrightError
from playwright.async_api import Frame
from pydantic import BaseModel, Field

from ..core.errors import Conflict, OutcomeUnknown, StepTimeout, ValidationFailed, VerificationFailed
from ..forms.engine import FormEngine
from ..forms.filler import _same as same_value
from ..forms.recognizer import fields_from_raw
from ..forms.schemas import FieldType, FormDraft, FormField, FormIssue, FormSchema, SourceRecord
from ..security.audit import canonical
from .interaction import INSPECT_JS, Target, click, fill_field, form_button, form_frame, page_text, read_field, settle
from .navigator import goto, require_clear
from .session import BrowserSession
from .verification import validation_errors

MAX_PAGES = 20


class PreparedPage(BaseModel):
    number: int
    title: str
    url: str
    fingerprint: str
    button: str = ""


class WebFormDraft(BaseModel):
    """A form filled in on the site and left unsubmitted, with what is needed to repeat it exactly."""

    url: str
    draft: FormDraft
    pages: list[PreparedPage]
    submit_button: str = ""
    #: True when the last page was reached, so nothing about the form is still unseen.
    reached_end: bool = False
    stopped_because: str = ""
    already_filled: dict[str, Any] = Field(default_factory=dict)
    screenshots: list[str] = Field(default_factory=list)

    @property
    def ready(self) -> bool:
        return self.reached_end and self.draft.ready and bool(self.submit_button)


class Submission(BaseModel):
    confirmed: bool
    reference: str = ""
    message: str
    url: str
    screenshot: str = ""


def _fingerprint(fields: list[FormField]) -> str:
    shape = [(f.name, f.label, f.type, f.required, [o.value for o in f.options]) for f in fields]
    return hashlib.sha256(canonical(shape).encode()).hexdigest()[:24]


async def _title(frame: Frame) -> str:
    return str(
        await frame.evaluate("() => (document.querySelector('h1,h2,legend') || {innerText: document.title}).innerText")
    ).strip()


async def _fields(frame: Frame, page: int) -> list[FormField]:
    return fields_from_raw(await frame.evaluate(INSPECT_JS), page=page)


def _applicable(fields: list[FormField]) -> list[FormField]:
    """Fields a person would see now, plus those whose display rule is declared in the page."""
    return [f for f in fields if not f.hidden or f.condition is not None]


async def recognise_live(session: BrowserSession, url: str) -> FormSchema:
    """The first page of a web form. Later pages can only be seen by completing the ones before them."""
    await goto(session, url)
    frame, _ = await form_frame(session)
    fields = await _fields(frame, 1)
    button, text = await form_button(frame)
    notes = [f"this is one page of several; '{text}' leads to the next"] if button == "next" else []
    hidden = [f.label for f in fields if f.hidden and f.condition is None]
    if hidden:
        notes.append("not shown until other answers are given: " + ", ".join(hidden))
    return FormSchema(form_name=await _title(frame), source=url, source_type="web", fields=fields, notes=notes)


async def _fill_page(
    session: BrowserSession, frame: Frame, fields: list[FormField], values: dict[str, Any], done: set[str]
) -> None:
    for field in fields:
        if field.name in done or field.name not in values:
            continue
        await fill_field(session, frame, field, values[field.name])
        done.add(field.name)


async def _read_back(frame: Frame, fields: list[FormField], values: dict[str, Any]) -> None:
    wrong = []
    for field in fields:
        if field.name in values:
            wanted = Path(str(values[field.name])).name if field.type == FieldType.FILE else values[field.name]
            found = await read_field(frame, field)
            if not same_value(field, wanted, found):
                wrong.append(f"{field.label}: entered '{wanted}', the page holds '{found}'")
    if wrong:
        raise VerificationFailed("the page did not keep the values entered", fields=wrong)


async def prepare(
    session: BrowserSession, url: str, record: SourceRecord, engine: FormEngine, *, provided: dict[str, Any] | None = None,
    approved_mappings: dict[str, str] | None = None, stay_on_page: bool = False,
) -> WebFormDraft:  # fmt: skip
    """Fill a form page by page. Only buttons that move to the next page are pressed.

    On a multi-page form, moving on sends the completed page to the site as an unsubmitted draft.
    ``stay_on_page`` prevents even that and stops after the first page.
    """
    opened = await goto(session, url)
    pages: list[PreparedPage] = []
    fields_all: list[FormField] = []
    mappings: list[Any] = []
    issues: list[FormIssue] = []
    already: dict[str, Any] = {}
    shots: list[str] = []
    button, submit_text, stopped, ready, name = "none", "", "", True, str(opened["title"])

    for number in range(1, MAX_PAGES + 1):
        frame, _ = await form_frame(session)
        title = await _title(frame)
        name = title if number == 1 else name
        done: set[str] = set()
        draft: FormDraft | None = None
        fields: list[FormField] = []
        for _ in range(4):  # answers can reveal further questions; look again until nothing new appears
            fields = _applicable(await _fields(frame, number))
            if number == 1 and not done:
                already.update({f.name: f.current_value for f in fields if f.current_value and f.type not in (FieldType.RADIO, FieldType.CHECKBOX, FieldType.SELECT)})  # fmt: skip
            form = FormSchema(form_name=title, source=url, source_type="web", fields=fields, pages=number)
            draft = engine.prepare(form, record, provided=provided, approved_mappings=approved_mappings)
            fresh = [f for f in fields if f.name in draft.values and f.name not in done]
            if not fresh:
                break
            await _fill_page(session, frame, fields, draft.values, done)
            await settle(session, 400)
        assert draft is not None
        await _read_back(frame, fields, draft.values)
        shots.append(await session.screenshot(f"page-{number}-{title}", full_page=True))
        fields_all += fields
        mappings += draft.mappings
        issues += draft.issues
        ready = ready and draft.ready
        button, text = await form_button(frame)
        pages.append(
            PreparedPage(
                number=number, title=title, url=session.page.url, fingerprint=_fingerprint(fields), button=text
            )
        )
        if button != "next":
            submit_text = text
            break
        if not draft.ready or draft.attestations:
            what = "it needs a declaration only you can give" if draft.ready else "answers are missing on this page"
            stopped = f"stopped at page {number} ('{title}') because {what}; later pages have not been seen"
            break
        if stay_on_page:
            stopped = f"stopped at page {number} so that nothing is sent to the site; later pages have not been seen"
            break
        before = (session.page.url, _fingerprint(fields))
        await click(session, Target(role="button", name=text))
        await require_clear(session)
        errors = await validation_errors(session)
        again, _ = await form_frame(session)
        if errors and _fingerprint(_applicable(await _fields(again, number))) == before[1]:
            issues += _site_issues(errors, fields)
            ready = False
            stopped = f"the site did not accept page {number}"
            shots.append(await session.screenshot(f"page-{number}-errors", full_page=True))
            break
        if (session.page.url, _fingerprint(_applicable(await _fields(again, number)))) == before:
            stopped = f"'{text}' did not lead to another page"
            ready = False
            break
    form = FormSchema(form_name=name, source=url, source_type="web", fields=fields_all, pages=len(pages))
    whole = FormDraft(form=form, subject=record.name, mappings=mappings, issues=issues, ready=ready and not stopped)
    return WebFormDraft(
        url=url, draft=whole, pages=pages, submit_button=submit_text if button == "submit" else "",
        reached_end=button != "next", stopped_because=stopped, screenshots=shots,
        already_filled={k: v for k, v in already.items() if k not in whole.values},
    )  # fmt: skip


def _site_issues(errors: list[dict[str, str]], fields: list[FormField]) -> list[FormIssue]:
    names = {f.name for f in fields}
    return [
        FormIssue(field=e["field"] if e["field"] in names else None, code="site_validation", message=f"the site says: {e['message']}")
        for e in errors
    ]  # fmt: skip


SUCCESS = re.compile(
    r"thank you|has been (received|submitted|sent)|(registration|application|submission|request|form) (was )?(received|submitted|complete)|"
    r"successfully|confirmation (number|reference)|your reference",
    re.I,
)
_REFERENCE = re.compile(
    r"\b(?:reference|ref|confirmation|application|submission|tracking)(?:\s+(?:number|no\.?|code|id))?(?:\s+is)?\s*[:#]?\s*([A-Z0-9][A-Z0-9/-]*\d[A-Z0-9/-]*)",
    re.I,
)


async def submit(
    session: BrowserSession, prepared: WebFormDraft, *, attestations: dict[str, Any] | None = None, success_text: str | None = None
) -> Submission:  # fmt: skip
    """Submit exactly what was approved. Raises ``OutcomeUnknown`` when the site's answer is unclear."""
    if not prepared.ready:
        raise ValidationFailed(
            "this form is not ready to submit", reason=prepared.stopped_because or "answers are missing"
        )
    values = {**prepared.draft.values, **(attestations or {})}
    outstanding = [
        m.label for m in prepared.draft.attestations if m.field not in values and _required(prepared, m.field)
    ]
    if outstanding:
        raise ValidationFailed("a person must first give: " + "; ".join(outstanding))
    await goto(session, prepared.url)
    for page in prepared.pages:
        frame, _ = await form_frame(session)
        done: set[str] = set()
        fields: list[FormField] = []
        for _ in range(4):
            fields = _applicable(await _fields(frame, page.number))
            if not [f for f in fields if f.name in values and f.name not in done and not _hidden_now(f, values)]:
                break
            await _fill_page(session, frame, [f for f in fields if not _hidden_now(f, values)], values, done)
            await settle(session, 400)
        if _fingerprint(fields) != page.fingerprint:
            raise Conflict(
                f"page {page.number} of the form has changed since it was approved, so nothing was submitted. Prepare it again"
            )
        await _read_back(frame, [f for f in fields if not _hidden_now(f, values)], values)
        last = page is prepared.pages[-1]
        await session.screenshot(f"submit-page-{page.number}", full_page=True)
        if not last:
            await click(session, Target(role="button", name=page.button))
            if errors := await validation_errors(session):
                raise ValidationFailed("the site did not accept the form; nothing was submitted", errors=errors)
    return await _press_submit(session, prepared, success_text)


def _required(prepared: WebFormDraft, name: str) -> bool:
    field = prepared.draft.form.field(name)
    return bool(field and field.required)


def _hidden_now(field: FormField, values: dict[str, Any]) -> bool:
    c = field.condition
    return c is not None and str(values.get(c.field, "")).lower() not in {v.lower() for v in c.values or ["true"]}


async def _press_submit(session: BrowserSession, prepared: WebFormDraft, success_text: str | None) -> Submission:
    before = session.page.url
    frame, _ = await form_frame(session)
    button = frame.get_by_role("button", name=prepared.submit_button, exact=True).filter(visible=True)
    async with session.act("submit", {"text": prepared.submit_button}, commit=True):
        await button.click(trial=True)  # proves the button can be pressed; still nothing has been sent
        try:
            await button.click(no_wait_after=True)
            await session.page.wait_for_timeout(150)
            await settle(session, 3000)
        except (PlaywrightError, StepTimeout) as exc:
            raise OutcomeUnknown(
                "the submit button was pressed but the site's answer was not received", reason=str(exc).splitlines()[0]
            ) from exc
    if session.page.url.startswith("chrome-error:"):
        raise OutcomeUnknown("the submit button was pressed but the connection failed before the site answered")
    text = await page_text(session, 50_000)
    shot = await session.screenshot("after-submit", full_page=True)
    errors = await validation_errors(session)
    if errors:
        raise ValidationFailed(
            "the site did not accept the form; nothing was submitted", errors=errors, screenshot=shot
        )
    if success_text:
        confirmed = success_text.lower() in text.lower()
    else:  # single-page applications confirm without changing the address
        confirmed = bool(SUCCESS.search(text)) and (
            session.page.url != before or not await _still_shows_form(session, prepared)
        )
    if not confirmed:
        raise OutcomeUnknown(
            "the site did not clearly confirm the submission; please check it", url=session.page.url, screenshot=shot
        )
    reference = _REFERENCE.search(text)
    message = next((ln.strip() for ln in text.splitlines() if SUCCESS.search(ln)), success_text or "")
    return Submission(
        confirmed=True,
        reference=reference[1] if reference else "",
        message=message[:300],
        url=session.page.url,
        screenshot=shot,
    )


async def _still_shows_form(session: BrowserSession, prepared: WebFormDraft) -> bool:
    raw = [r for f in session.page.frames for r in await f.evaluate(INSPECT_JS) if r["visible"]]
    names = {f.name for f in prepared.draft.form.fields}
    return any(r["name"] in names for r in raw)
