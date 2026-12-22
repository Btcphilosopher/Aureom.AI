"""The browser engine against the local test application: real pages, real submissions, real failures."""

from __future__ import annotations

from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from typing import Any

import pytest
from cryptography.fernet import Fernet

from genii_automater.browser import interaction as ui
from genii_automater.browser import navigator, web_forms
from genii_automater.browser.manager import BrowserManager
from genii_automater.browser.replay import replay
from genii_automater.browser.verification import Expectation, verify
from genii_automater.config import Settings
from genii_automater.core.errors import (
    Conflict,
    HumanInterventionRequired,
    OutcomeUnknown,
    PermissionDenied,
    TransientError,
    ValidationFailed,
)  # fmt: skip
from genii_automater.forms.engine import FormEngine
from genii_automater.forms.schemas import SourceRecord
from genii_automater.forms.sources import load_source
from genii_automater.security.secrets import Vault
from genii_automater.storage.database import Database
from genii_automater.testenv.app import TestEnvironment

pytestmark = pytest.mark.browser
ORG = "org_test"


@pytest.fixture()
def env() -> Iterator[TestEnvironment]:
    with TestEnvironment() as e:
        yield e


@pytest.fixture()
async def browser(tmp_path: Path, env: TestEnvironment) -> AsyncIterator[BrowserManager]:
    settings = Settings(
        home=tmp_path / "home", allowed_private_hosts=[f"127.0.0.1:{env.port}"], browser_timeout_ms=5000, _env_file=None
    )  # type: ignore[call-arg]
    settings.ensure_dirs()
    db = Database(settings.resolved_database_url)
    db.create_all()
    manager = BrowserManager(settings, db, Vault(Fernet.generate_key()))
    yield manager
    await manager.close()
    db.dispose()


@pytest.fixture()
def opened(browser: BrowserManager, tmp_path: Path) -> Any:
    def make(**kw: Any) -> Any:
        return browser.session(**{"org_id": ORG, "outdir": tmp_path / "run", "allowed_domains": ["127.0.0.1"], **kw})

    return make


@pytest.fixture()
def company(sample_dir: Path) -> SourceRecord:
    return load_source(sample_dir / "company.xlsx")[0]


FORM = "/portal/register/1"
ANSWERS = {"insuranceExpiry": "31 March 2027"}


async def _prepared(
    opened: Any, env: TestEnvironment, company: SourceRecord, answers: dict[str, Any] | None = None
) -> web_forms.WebFormDraft:
    async with opened() as s:
        return await web_forms.prepare(s, env.url + FORM, company, FormEngine(), provided=answers or ANSWERS)


# --- forms ---------------------------------------------------------------------------------------


async def test_live_form_recognition(opened: Any, env: TestEnvironment) -> None:
    async with opened() as s:
        form = await web_forms.recognise_live(s, env.url + FORM)
    f = {x.name: x for x in form.fields}
    assert f["companyName"].required and f["companyName"].max_length == 120
    assert f["vatNo"].condition and f["vatNo"].condition.values == ["yes"]
    assert f["companyType"].options[0].label == "Private limited company"
    assert "Continue" in form.notes[0]


async def test_multi_page_form_is_prepared_and_not_submitted(
    opened: Any, env: TestEnvironment, company: SourceRecord
) -> None:
    p = await _prepared(opened, env, company)
    assert p.ready and p.submit_button == "Submit registration" and len(p.pages) == 3
    v = p.draft.values
    assert v["companyType"] == "ltd" and v["vatRegistered"] == "yes" and v["vatNo"] == "GB 482 7165 03"
    assert v["incorporated"] == "2015-03-09" and v["staff"] == "b" and v["insuranceExpiry"] == "2027-03-31"
    assert [m.field for m in p.draft.attestations] == ["declaration"]
    assert all(Path(x).exists() for x in p.screenshots) and len(p.screenshots) == 3
    assert env.state.registrations == [], "preparing must not submit"


async def test_missing_answer_is_reported(opened: Any, env: TestEnvironment, company: SourceRecord) -> None:
    async with opened() as s:
        p = await web_forms.prepare(s, env.url + FORM, company, FormEngine())
    assert not p.ready and [m.field for m in p.draft.needs_input] == ["insuranceExpiry"]
    company.values = [v for v in company.values if v.key != "Date of incorporation"]
    async with opened() as s:
        q = await web_forms.prepare(s, env.url + FORM, company, FormEngine())
    assert not q.reached_end and len(q.pages) == 1 and "later pages have not been seen" in q.stopped_because


async def test_approved_form_is_submitted_exactly(opened: Any, env: TestEnvironment, company: SourceRecord) -> None:
    p = await _prepared(opened, env, company)
    p = web_forms.WebFormDraft.model_validate_json(p.model_dump_json())  # as it is after an approval days later
    async with opened() as s:
        with pytest.raises(ValidationFailed, match="accurate"):
            await web_forms.submit(s, p)
        done = await web_forms.submit(s, p, attestations={"declaration": True})
    assert done.confirmed and done.reference == "SUP-0001"
    saved = env.state.registrations[0]
    assert {k: saved[k] for k in p.draft.values} == p.draft.values and saved["declaration"] == "yes"


async def test_duplicate_submission_is_refused_by_the_site(
    opened: Any, env: TestEnvironment, company: SourceRecord
) -> None:
    p = await _prepared(opened, env, company)
    async with opened() as s:
        await web_forms.submit(s, p, attestations={"declaration": True})
    async with opened() as s:
        with pytest.raises(ValidationFailed) as e:
            await web_forms.submit(s, p, attestations={"declaration": True})
    assert "already been received" in str(e.value.detail["errors"]) and len(env.state.registrations) == 1


async def test_unexpected_site_validation(opened: Any, env: TestEnvironment, company: SourceRecord) -> None:
    env.state.strict_phone = True
    p = await _prepared(opened, env, company)
    assert not p.ready and p.stopped_because == "the site did not accept page 2"
    issue = next(i for i in p.draft.issues if i.code == "site_validation")
    assert issue.field == "contactPhone" and "country code" in issue.message
    fixed = await _prepared(opened, env, company, {**ANSWERS, "contactPhone": "+44 114 496 0182"})
    assert fixed.ready


async def test_changed_form_is_not_submitted(opened: Any, env: TestEnvironment, company: SourceRecord) -> None:
    p = await _prepared(opened, env, company)
    env.state.changed = True
    async with opened() as s:
        with pytest.raises(Conflict, match="changed since it was approved"):
            await web_forms.submit(s, p, attestations={"declaration": True})
    assert env.state.registrations == []


async def test_no_answer_after_submit_is_unknown_not_failed(
    opened: Any, env: TestEnvironment, company: SourceRecord
) -> None:
    p = await _prepared(opened, env, company)
    async with opened() as s:
        original = s.act

        def act(kind: str, *a: Any, **k: Any) -> Any:
            if kind == "submit":
                env.state.fail_next = 1  # the server falls over exactly when the form arrives
            return original(kind, *a, **k)

        s.act = act
        with pytest.raises(OutcomeUnknown):
            await web_forms.submit(s, p, attestations={"declaration": True})


async def test_upload_and_failed_upload(
    opened: Any, env: TestEnvironment, company: SourceRecord, sample_dir: Path
) -> None:
    certificate = str(sample_dir / "invoices" / "brackwell-1042.pdf")
    p = await _prepared(opened, env, company, {**ANSWERS, "certificate": certificate})
    assert p.draft.values["certificate"] == certificate
    env.state.reject_uploads = True
    async with opened() as s:
        with pytest.raises(ValidationFailed) as e:
            await web_forms.submit(s, p, attestations={"declaration": True})
    assert "upload failed" in str(e.value.detail["errors"]) and not env.state.registrations
    env.state.reject_uploads = False
    async with opened() as s:
        await web_forms.submit(s, p, attestations={"declaration": True})
    assert env.state.registrations[0]["certificate_size"] == Path(certificate).stat().st_size


# --- controls ------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "kind", "method", "commit"),
    [("Continue", "submit", "post", False), ("Save and continue", "submit", "post", False), ("Submit registration", "submit", "post", True),
     ("Pay now", "button", None, True), ("Search", "submit", "get", False), ("Aceptar", "submit", "post", True),
     ("Cancel", "button", None, False), ("Cancel order", "button", None, True), ("Show details", "button", None, False)],
)  # fmt: skip
def test_consequential_buttons_are_recognised(text: str, kind: str, method: str | None, commit: bool) -> None:
    assert ui.is_commit({"text": text, "type": kind, "method": method}) is commit


async def test_plain_click_cannot_submit(opened: Any, env: TestEnvironment) -> None:
    async with opened() as s:
        await navigator.goto(s, env.url + "/account/login", allow=("signin",))
        await s.page.evaluate("document.querySelector('button').textContent = 'Send payment'")
        with pytest.raises(PermissionDenied, match="Level 4"):
            await ui.click(s, ui.Target(text="Send payment"))
        assert s.actions[-1].commit and not s.actions[-1].ok


async def test_ambiguous_target_is_an_error(opened: Any, env: TestEnvironment) -> None:
    async with opened() as s:
        await navigator.goto(s, env.url + "/crm")
        await s.page.evaluate("document.body.insertAdjacentHTML('beforeend','<a href=#>Open</a><a href=#>Open</a>')")
        with pytest.raises(ValidationFailed, match="more specific"):
            await ui.click(s, ui.Target(text="Open"))


async def test_visual_fallback_on_a_canvas(opened: Any, env: TestEnvironment) -> None:
    async with opened() as s:
        await navigator.goto(s, env.url + "/legacy")
        await ui.click(s, ui.Target(visual="Refresh stock"))
        assert (await verify(s, Expectation(text="Stock refreshed")))["ok"]
        with pytest.raises(PermissionDenied):
            await ui.click(s, ui.Target(visual="Close period"))


# --- sign-in, barriers and profiles --------------------------------------------------------------


async def test_sign_in_table_and_download(opened: Any, browser: BrowserManager, env: TestEnvironment) -> None:
    browser.save_profile(ORG, "orders", ["127.0.0.1"], True, "usr")
    async with opened(profile="orders") as s:
        await navigator.sign_in(s, env.url + "/account/login", env.state.username, env.state.password)
        await navigator.goto(s, env.url + "/account/orders")
        table = await ui.extract_paginated_table(s, ui.Target(text="Next page"))
        assert table["pages"] == 3 and len(table["rows"]) == 24 and table["header"][0] == "Order"
        path = await ui.download(s, ui.Target(text="Download all orders"))
        assert path.read_text().count("\n") == 25
        assert env.state.password not in s.report().model_dump_json()
    async with opened(profile="orders") as s:  # a later session carries on signed in
        await navigator.goto(s, env.url + "/account/orders")
        assert "Orders" in await ui.page_text(s)
    async with opened() as s:  # another session shares nothing
        with pytest.raises(HumanInterventionRequired):
            await navigator.goto(s, env.url + "/account/orders")


async def test_wrong_password_is_reported(opened: Any, env: TestEnvironment) -> None:
    async with opened() as s:
        with pytest.raises(ValidationFailed, match="did not accept"):
            await navigator.sign_in(s, env.url + "/account/login", env.state.username, "wrong")


async def test_mfa_and_captcha_stop_for_a_person(opened: Any, env: TestEnvironment) -> None:
    env.state.mfa = True
    async with opened() as s:
        with pytest.raises(HumanInterventionRequired) as e:
            await navigator.sign_in(s, env.url + "/account/login", env.state.username, env.state.password)
        assert e.value.detail["kind"] == "mfa"
        with pytest.raises(HumanInterventionRequired) as e:
            await navigator.goto(s, env.url + "/captcha")
        assert e.value.detail["kind"] == "captcha"


# --- network policy ------------------------------------------------------------------------------


async def test_domain_allowlist_covers_redirects_and_scripts(opened: Any, env: TestEnvironment) -> None:
    outside = f"http://localhost:{env.port}/crm"  # same server, but a host that is not on the list
    async with opened() as s:
        with pytest.raises(PermissionDenied):
            await navigator.goto(s, outside)
        with pytest.raises(PermissionDenied):
            await navigator.goto(s, f"{env.url}/redirect-out?to={outside}")
        seen = len(env.state.requests)
        await navigator.goto(s, f"{env.url}/leaky?to={outside}")
        await s.page.wait_for_timeout(300)
        assert not [r for r in env.state.requests[seen:] if "/crm" in r], "nothing reached the other host"
        assert s.report().blocked_hosts == ["localhost"]


async def test_private_addresses_need_an_explicit_entry(
    opened: Any, env: TestEnvironment, browser: BrowserManager
) -> None:
    browser.settings.allowed_private_hosts = []
    async with opened() as s:
        with pytest.raises(PermissionDenied):
            await navigator.goto(s, env.url)


async def test_profile_domains_are_a_ceiling(opened: Any, browser: BrowserManager, env: TestEnvironment) -> None:
    browser.save_profile(ORG, "narrow", ["portal.example.com"], False, "usr")
    async with opened(profile="narrow", allowed_domains=["127.0.0.1"]) as s:
        with pytest.raises(PermissionDenied):
            await navigator.goto(s, env.url)


# --- failures ------------------------------------------------------------------------------------


async def test_server_error_and_dead_server_are_transient(opened: Any, env: TestEnvironment) -> None:
    async with opened() as s:
        env.state.fail_next = 1
        with pytest.raises(TransientError):
            await navigator.goto(s, env.url)
        await navigator.goto(s, env.url)
    env.stop()
    async with opened() as s:
        with pytest.raises(TransientError):
            await navigator.goto(s, env.url)


async def test_slow_page_times_out(opened: Any, env: TestEnvironment, browser: BrowserManager) -> None:
    browser.settings.browser_timeout_ms = 400
    env.state.delay = 2
    async with opened() as s:
        with pytest.raises(TransientError) as e:
            await navigator.goto(s, env.url)
        assert e.value.code == "timeout"


async def test_replay_stops_before_a_commit(opened: Any, env: TestEnvironment, company: SourceRecord) -> None:
    p = await _prepared(opened, env, company)
    async with opened() as s:
        await web_forms.submit(s, p, attestations={"declaration": True})
        history = s.report().actions
    async with opened() as s:
        result = await replay(s, history)
    assert result["stopped"].startswith("before 'Submit registration'") and result["replayed"] > 15
    assert len(env.state.registrations) == 1
