"""Websites, in isolated sessions limited to named domains."""

from __future__ import annotations

import hashlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from ...browser import interaction as ui
from ...browser import navigator, web_forms
from ...browser.interaction import Target
from ...browser.manager import domain_of
from ...browser.session import BrowserSession
from ...browser.verification import Expectation, confirm
from ...core.errors import GeniiError, NotConfigured, OutcomeUnknown, ValidationFailed
from ...forms.ontology import normalise
from ...security.audit import canonical
from ...security.permissions import Level, Scope
from .base import Check, NeedInput, Node, NodeResult, Params, StepContext, register
from .forms import SourceParams, attestations, engine_for, gather, learn_choices, questions, summary_rows


class Site(Params):
    url: str
    allowed_domains: list[str] = Field(
        default_factory=list, description="Domains the session may reach; the address's own when empty"
    )
    profile: str | None = Field(None, description="Browser profile holding a sign-in")


@asynccontextmanager
async def session(p: Site, ctx: StepContext) -> AsyncIterator[BrowserSession]:
    domains = p.allowed_domains or [domain_of(p.url)]
    async with ctx.runtime.browsers.session(org_id=ctx.org_id, outdir=ctx.outdir / "browser" / _slug(ctx.step_key), allowed_domains=domains, profile=p.profile) as s:  # fmt: skip
        ctx.runtime.browser_sessions[ctx.execution_id] = s
        try:
            yield s
        except GeniiError as exc:
            if shot := exc.detail.pop("screenshot", None):  # people see workspace paths, never the server's own
                exc.detail["screenshots"] = [ctx.rel(shot)]
            raise
        finally:
            ctx.runtime.browser_sessions.pop(ctx.execution_id, None)


def _slug(key: str) -> str:
    return "".join(c if c.isalnum() else "-" for c in key)


def evidence(s: BrowserSession, ctx: StepContext) -> dict[str, Any]:
    r = s.report()
    return {
        "screenshots": [ctx.rel(x) for x in r.screenshots], "blocked_hosts": r.blocked_hosts,
        "actions": [a.model_dump(mode="json") | ({"screenshot": ctx.rel(a.screenshot)} if a.screenshot else {}) for a in r.actions],
    }  # fmt: skip


class ReadPageParams(Site):
    next_page: Target | None = Field(None, description="Control that leads to the next page of a table")
    max_pages: int = Field(50, ge=1, le=500)


@register
class ReadPage(Node[ReadPageParams]):
    type, title, category = "browser.read", "Read a web page", "Browser"
    description = "Opens a page and extracts its text and tables, following a table over several pages if asked"
    application, scopes = "Browser", (Scope.BROWSER,)
    params = ReadPageParams
    outputs = {
        "text": "Text",
        "tables": "Tables",
        "title": "Page title",
        "url": "Final address",
        "screenshots": "Pictures",
    }
    typical_seconds = 6

    async def run(self, p: ReadPageParams, ctx: StepContext) -> NodeResult:
        async with session(p, ctx) as s:
            page = await navigator.goto(s, p.url)
            tables = (
                [await ui.extract_paginated_table(s, p.next_page, max_pages=p.max_pages)]
                if p.next_page
                else await ui.extract_tables(s)
            )
            text = await ui.page_text(s)
            await s.screenshot("page", full_page=True)
            return NodeResult(
                {"text": text, "tables": tables, "title": page["title"], "url": s.page.url, **evidence(s, ctx)}
            )


class Step(Params):
    action: Literal[
        "open",
        "click",
        "enter",
        "choose",
        "check",
        "uncheck",
        "upload",
        "download",
        "read_table",
        "wait_for",
        "screenshot",
    ]
    target: Target | None = None
    value: str = ""

    @model_validator(mode="after")
    def _complete(self) -> Self:
        if (
            self.action in ("click", "enter", "choose", "check", "uncheck", "upload", "download")
            and self.target is None
        ):
            raise ValueError(f"'{self.action}' needs a target")
        if self.action in ("open", "enter", "choose", "upload", "wait_for") and not self.value:
            raise ValueError(f"'{self.action}' needs a value")
        return self

    def describe(self) -> str:
        t = self.target.describe() if self.target else {}
        where = next(iter(t.values()), "")
        return " ".join(
            x
            for x in (
                self.action.replace("_", " "),
                f"'{where}'" if where else "",
                f"with '{self.value}'" if self.value and where else self.value,
            )
            if x
        )


class ActionParams(Site):
    steps: list[Step] = Field(default_factory=list)
    expect: Expectation | None = Field(None, description="What must be true on the page at the end")


async def perform(
    s: BrowserSession, steps: list[Step], ctx: StepContext, *, commit_last: bool = False
) -> dict[str, Any]:
    out: dict[str, Any] = {"downloads": [], "tables": []}
    for i, step in enumerate(steps):
        await ctx.progress(step.describe())
        t = step.target
        if step.action == "open":
            await navigator.goto(s, step.value)
        elif step.action == "wait_for":
            await confirm(s, Expectation(text=step.value))
        elif step.action == "screenshot":
            await s.screenshot(step.value or f"step-{i + 1}", full_page=True)
        elif step.action == "read_table":
            out["tables"] += await ui.extract_tables(s)
        else:
            assert t is not None
            if step.action == "click":
                await (ui.click_visual(s, t.visual, allow_commit=commit_last and i == len(steps) - 1) if t.visual else
                       ui.click(s, t, allow_commit=commit_last and i == len(steps) - 1))  # fmt: skip
                await navigator.require_clear(s)
            elif step.action == "enter":
                await ui.enter_text(s, t, step.value)
            elif step.action == "choose":
                await ui.choose(s, t, step.value)
            elif step.action in ("check", "uncheck"):
                await ui.set_checked(s, t, step.action == "check")
            elif step.action == "upload":
                await ui.upload(s, t, ctx.path(step.value))
            elif step.action == "download":
                out["downloads"].append(ctx.rel(await ui.download(s, t)))
    return out


@register
class BrowserAction(Node[ActionParams]):
    type, title, category = "browser.action", "Browser action", "Browser"
    description = (
        "Navigates, searches, fills fields and downloads. Buttons that would submit, pay, delete or publish are refused"
    )
    application, level, scopes = "Browser", Level.PREPARE, (Scope.BROWSER,)
    params = ActionParams
    outputs = {
        "downloads": "Downloaded files",
        "tables": "Tables read",
        "text": "Text of the last page",
        "url": "Final address",
        "expectation": "What was confirmed",
    }
    typical_seconds = 12

    async def run(self, p: ActionParams, ctx: StepContext) -> NodeResult:
        async with session(p, ctx) as s:
            await navigator.goto(s, p.url)
            out = await perform(s, p.steps, ctx)
            confirmed = await confirm(s, p.expect) if p.expect else {}
            text = await ui.page_text(s)
            await s.screenshot("end", full_page=True)
            return NodeResult({**out, "text": text, "url": s.page.url, "expectation": confirmed, **evidence(s, ctx)})


class CommitParams(ActionParams):
    steps: list[Step] = Field(min_length=1, description="The last step is the consequential one")
    expect: Expectation = Field(description="What proves that it worked")


@register
class BrowserCommit(Node[CommitParams]):
    type, title, category = "browser.commit", "Browser commitment", "Browser"
    description = "Carries out steps that end by pressing a consequential button, after approval of exactly those steps"
    application, level, scopes, idempotent = "Browser", Level.COMMIT, (Scope.BROWSER, Scope.BROWSER_COMMIT), False
    params = CommitParams
    outputs = {"url": "Final address", "expectation": "What was confirmed", "screenshots": "Pictures"}
    typical_seconds = 15

    async def preview(self, p: CommitParams, ctx: StepContext) -> dict[str, Any]:
        return {
            "website": p.url,
            "steps": [s.describe() for s in p.steps],
            "expected": p.expect.model_dump(exclude_none=True),
        }

    async def run(self, p: CommitParams, ctx: StepContext) -> NodeResult:
        async with session(p, ctx) as s:
            await navigator.goto(s, p.url)
            await perform(s, p.steps[:-1], ctx)
            await s.screenshot("before-commit", full_page=True)
            await perform(s, p.steps[-1:], ctx, commit_last=True)
            try:
                confirmed = await confirm(s, p.expect)
            except GeniiError as exc:
                await s.screenshot("unconfirmed", full_page=True)
                raise OutcomeUnknown(
                    f"the button was pressed, but the expected result was not seen: {exc.message}",
                    screenshots=evidence(s, ctx)["screenshots"],
                ) from exc
            await s.screenshot("after-commit", full_page=True)
            return NodeResult({"url": s.page.url, "expectation": confirmed, **evidence(s, ctx)})


class SignInParams(Site):
    profile: str = Field(description="Profile that keeps the sign-in")
    username: str
    password: str = Field(description="A secret, as secret://name")


@register
class SignIn(Node[SignInParams]):
    type, title, category = "browser.sign_in", "Sign in to a website", "Browser"
    description = (
        "Signs in with a stored credential and keeps the session, encrypted. Codes and CAPTCHAs are left to a person"
    )
    application, level, scopes = "Browser", Level.PREPARE, (Scope.BROWSER,)
    params = SignInParams
    outputs = {"signed_in": "True once signed in", "profile": "Profile holding the session"}
    typical_seconds = 8

    async def run(self, p: SignInParams, ctx: StepContext) -> NodeResult:
        profile = ctx.runtime.browsers.profile(ctx.org_id, p.profile)
        if not profile["persist_session"]:
            raise NotConfigured(f"browser profile '{p.profile}' is not set to keep sign-ins")
        async with session(p, ctx) as s:
            out = await navigator.sign_in(s, p.url, p.username, ctx.runtime.secrets.resolve(ctx.org_id, p.password))
            return NodeResult({"signed_in": True, "profile": p.profile, **out, **evidence(s, ctx)})


@register
class AnalyseWebForm(Node[Site]):
    type, title, category = "browser.analyse_form", "Read a web form", "Forms"
    description = "Finds the fields of a form on a website: labels, types, rules and conditions"
    application, scopes = "Browser", (Scope.BROWSER,)
    params = Site
    outputs = {"form": "Structure of the form", "fields": "How many fields"}
    typical_seconds = 6

    async def run(self, p: Site, ctx: StepContext) -> NodeResult:
        async with session(p, ctx) as s:
            form = await web_forms.recognise_live(s, p.url)
            return NodeResult({"form": form.model_dump(mode="json"), "fields": len(form.fields), **evidence(s, ctx)})


class PrepareFormParams(Site, SourceParams):
    stay_on_page: bool = Field(
        False, description="Stop before moving to a second page, which would send the first to the site as a draft"
    )
    attachments: dict[str, str] = Field(default_factory=dict, description="Files for upload fields, by field label")


@register
class PrepareWebForm(Node[PrepareFormParams]):
    type, title, category = "browser.prepare_form", "Complete a web form", "Forms"
    description = "Fills a form on a website, page by page, checks it, and stops in front of the submit button"
    application, level, scopes = "Browser", Level.PREPARE, (Scope.BROWSER, Scope.FORMS_PREPARE, Scope.FILES_READ)
    params = PrepareFormParams
    outputs = {
        "prepared": "The completed form, for a submitting step",
        "ready": "Whether it can be submitted",
        "review": "Each field with value, source and confidence",
        "issues": "What needs attention",
        "attestations": "Declarations only a person can give",
    }
    typical_seconds = 25

    async def run(self, p: PrepareFormParams, ctx: StepContext) -> NodeResult:
        record = gather(p, ctx)
        engine = engine_for(ctx)
        files = {label: str(ctx.path(f)) for label, f in p.attachments.items()}
        known = ctx.runtime.memory.mappings(ctx.org_id, ctx.project_id)
        async with session(p, ctx) as s:
            done = await web_forms.prepare(
                s,
                p.url,
                record,
                engine,
                provided={**files, **ctx.answers},
                approved_mappings=known,
                stay_on_page=p.stay_on_page,
            )
            proof = evidence(s, ctx)
        done.screenshots = [ctx.rel(x) for x in done.screenshots]
        blocking = [q for q in questions(done.draft) if q["required"] or q["status"] in ("review", "conflict")]
        if blocking and p.ask and not ctx.test_mode:
            raise NeedInput(
                f"{done.draft.form.form_name}: {len(blocking)} {'answer is' if len(blocking) == 1 else 'answers are'} needed", blocking,
                {"form": done.draft.form.form_name, "website": p.url, "note": done.stopped_because, "screenshots": proof["screenshots"]},
            )  # fmt: skip
        if ctx.answers:
            learned = learn_choices(done.draft, engine.prepare(done.draft.form, record, approved_mappings=known), ctx)
            ctx.runtime.memory.learn_mappings(
                ctx.org_id, ctx.project_id, learned, f"chosen by a person in run {ctx.execution_id}"
            )
        ctx.runtime.record_document(
            ctx, None, hashlib.sha256(canonical(done.draft.values).encode()).hexdigest(), "form", done.draft.confidence,
            {"form": done.draft.form.form_name, "subject": done.draft.subject, "website": p.url}, "completed" if done.ready else "incomplete", kind="form",
        )  # fmt: skip
        return NodeResult({
            "prepared": done.model_dump(mode="json"), "ready": done.ready, "stopped_because": done.stopped_because, "review": summary_rows(done.draft),
            "issues": [i.model_dump() for i in done.draft.issues], "attestations": attestations(done.draft), "confidence": done.draft.confidence,
            "pages": len(done.pages), **proof,
        })  # fmt: skip


class SubmitFormParams(Params):
    prepared: web_forms.WebFormDraft
    allowed_domains: list[str] = Field(default_factory=list)
    profile: str | None = None
    success_text: str | None = Field(None, description="Words that prove the site accepted the form")


@register
class SubmitWebForm(Node[SubmitFormParams]):
    type, title, category = "browser.submit_form", "Submit a web form", "Forms"
    description = "Submits exactly the values that were approved. If the form has changed since, nothing is submitted"
    application, level, scopes, idempotent = "Browser", Level.COMMIT, (Scope.BROWSER, Scope.FORMS_SUBMIT), False
    params = SubmitFormParams
    outputs = {
        "confirmed": "True once the site confirmed",
        "reference": "The site's reference",
        "message": "What the site said",
        "screenshots": "Pictures",
    }
    typical_seconds = 20

    async def preview(self, p: SubmitFormParams, ctx: StepContext) -> dict[str, Any]:
        d = p.prepared.draft
        return {
            "website": p.prepared.url, "form": d.form.form_name, "subject": d.subject, "button": p.prepared.submit_button, "values": summary_rows(d),
            "attestations": attestations(d), "warnings": [i.message for i in d.issues], "already_filled": p.prepared.already_filled,
            "screenshots": p.prepared.screenshots,
        }  # fmt: skip

    def commit_key(self, p: SubmitFormParams, ctx: StepContext) -> str | None:
        """One submission of a form for one subject, whichever run makes it."""
        d = p.prepared.draft
        return hashlib.sha256(canonical([p.prepared.url, normalise(d.subject) or d.subject]).encode()).hexdigest()

    async def run(self, p: SubmitFormParams, ctx: StepContext) -> NodeResult:
        given = ctx.approval_response.get("attestations") or {}
        if not p.prepared.ready:
            raise ValidationFailed(
                "the form is not complete", reason=p.prepared.stopped_because or "answers are missing"
            )
        site = Site(url=p.prepared.url, allowed_domains=p.allowed_domains, profile=p.profile)
        async with session(site, ctx) as s:
            done = await web_forms.submit(s, p.prepared, attestations=given, success_text=p.success_text)
            proof = evidence(s, ctx)
        d = p.prepared.draft
        memory = ctx.runtime.memory
        memory.learn_mappings(
            ctx.org_id,
            ctx.project_id,
            engine_for(ctx).learned_mappings(d),
            f"approved submission in run {ctx.execution_id}",
        )
        memory.remember(
            ctx.org_id, "navigation", p.prepared.url, {"form": d.form.form_name, "pages": [{"title": x.title, "button": x.button} for x in p.prepared.pages], "submit_button": p.prepared.submit_button},
            project_id=ctx.project_id, source=f"run {ctx.execution_id}",
        )  # fmt: skip
        return NodeResult(
            {
                "confirmed": done.confirmed,
                "reference": done.reference,
                "message": done.message,
                "url": done.url,
                **proof,
            }
        )

    async def verify(self, p: SubmitFormParams, result: NodeResult, ctx: StepContext) -> list[Check]:
        return [
            Check(
                "the site confirmed the submission",
                result.output.get("confirmed", bool(result.output.get("confirmed_by"))),
                result.output.get("message"),
            )
        ]
