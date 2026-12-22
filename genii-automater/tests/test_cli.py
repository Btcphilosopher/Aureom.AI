"""The command line, run as a person would run it."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

from genii_automater.config import Settings
from genii_automater.console import Desk, ask_questions, wants_current_folder
from genii_automater.demos import DEMOS, run_demos
from genii_automater.doctor import examine
from genii_automater.testenv import samples


@pytest.fixture
def genii(tmp_path: Path) -> Any:
    def call(*args: str, cwd: Path | None = None, expect: int = 0, stdin: str = "") -> str:
        env = {k: v for k, v in os.environ.items() if not k.startswith("GENII_")}
        env |= {
            "GENII_HOME": str(tmp_path / "home"),
            "GENII_LLM_PROVIDER": "none",
            "COLUMNS": "160",
            "TZ": "Europe/London",
        }
        done = subprocess.run([sys.executable, "-m", "genii_automater.main", *args], cwd=cwd or tmp_path, env=env, capture_output=True, text=True, timeout=90, input=stdin)  # fmt: skip
        assert done.returncode == expect, done.stdout + done.stderr
        return done.stdout + done.stderr

    return call


def test_plain_words_run_from_the_folder_one_is_in(genii: Any, sample_dir: Path) -> None:
    say = "extract every invoice from this folder and produce an Excel summary".split()
    before = {p.name: p.read_bytes() for p in (sample_dir / "invoices").iterdir()}
    shown = genii("automate", *say, "--plan", cwd=sample_dir / "invoices")
    assert "What I understood" in shown and "Highest level" in shown and "Estimated time" in shown
    assert "Nothing yet" in genii("runs")  # showing a plan runs nothing
    unapproved = genii("automate", *say, cwd=sample_dir / "invoices")
    assert "waiting for you to approve the plan" in unapproved and "Nothing yet" in genii("runs")
    done = genii("automate", *say, "--yes", cwd=sample_dir / "invoices")
    book = next(Path(x.split("workbook ", 1)[1]) for x in done.splitlines() if x.strip().startswith("workbook "))
    assert book.is_file() and "Completed" in done
    assert before == {p.name: p.read_bytes() for p in (sample_dir / "invoices").iterdir()}


def test_a_waiting_run_is_continued_with_an_answer(genii: Any, sample_dir: Path) -> None:
    done = genii("automate", "complete this supplier registration form using the company spreadsheet", "-y",
                 "-f", str(sample_dir / "supplier-form.pdf"), "-f", str(sample_dir / "company.xlsx"))  # fmt: skip
    ask = next(w for w in done.split() if w.startswith("apr_"))
    ex = json.loads(genii("show", next(w for w in genii("runs").split() if w.startswith("exe_")), "--json"))
    field = next(a for a in ex["approvals"] if a["id"] == ask)["preview"]["fields"][0]["name"]
    for wrong in ({"no such field": "30/06/2027"}, {field: "31/02/2027"}):
        refused = genii("approvals", "answer", ask, "--answers", json.dumps(wrong), expect=1)
        assert "Traceback" not in refused, refused
    done = genii("approvals", "answer", ask, "--answers", json.dumps({field: "2027-06-30"}))
    review = [w for w in done.split() if w.startswith("apr_")][-1]
    assert "Completed" in genii("approvals", "answer", review, "--approve")
    assert "intact" in genii("audit", "verify")


def test_mistakes_are_one_plain_line(genii: Any, tmp_path: Path) -> None:
    for args in (["show", "exe_nothing"], ["run", "aut_nothing"], ["automate", "do something wonderful", "-y"]):
        shown = genii(*args, expect=1)
        assert "Traceback" not in shown and shown.strip()


def test_secrets_come_from_standard_input(genii: Any) -> None:
    assert "secret://crm" in genii("secret", "set", "crm", stdin="s3cret-token\n")
    assert genii("secret", "list").strip() == "crm" and "s3cret" not in genii("secret", "list")


def test_when_the_current_folder_is_meant() -> None:
    for yes in (
        "extract every invoice from this folder",
        "complete these supplier registration forms",
        "from these workbooks",
    ):
        assert wants_current_folder(yes), yes
    for no in ("identify emails requiring a response", "update the CRM with the approved customer information"):
        assert not wants_current_folder(no), no


async def test_doctor_reports_without_failing(tmp_path: Path) -> None:
    found = {f.name: f for f in await examine(Settings(home=tmp_path / "h", llm_provider="none", _env_file=None))}  # type: ignore[call-arg]
    assert found["Browser"].status == "ok" and found["Database"].status == "ok"
    assert found["Language model"].status == "optional" and all(f.remedy for f in found.values() if f.status != "ok")


async def test_folders_are_copied_not_moved(tmp_path: Path) -> None:
    (tmp_path / "in").mkdir()
    samples.company_workbook(tmp_path / "in" / "company.xlsx")
    async with Desk(Settings(home=tmp_path / "h", llm_provider="none", _env_file=None)) as desk:  # type: ignore[call-arg]
        given = desk.bring_in([tmp_path / "in"])[0]
        assert [f.name for f in desk.path(given).iterdir()] == ["company.xlsx"]
    assert (tmp_path / "in" / "company.xlsx").exists()


@pytest.mark.parametrize("which", sorted(DEMOS))
async def test_demonstrations(which: str, tmp_path: Path) -> None:
    assert await run_demos(which, approve=True, home=tmp_path) == 0


def test_the_examples_match_the_templates_and_run(genii: Any, tmp_path: Path) -> None:
    root = Path(__file__).parents[1]
    sys.path.insert(0, str(root / "scripts"))
    try:
        from export_examples import text, workflows  # type: ignore[import-not-found]
    finally:
        sys.path.pop(0)
    for name, d in workflows().items():
        assert (root / "examples" / name / "workflow.json").read_text() == text(d), "run scripts/export_examples.py"
        assert (root / "examples" / name / "README.md").is_file()

    genii("samples", "invoices", "invoices")
    assert "is not empty" in genii("samples", "invoices", "invoices", expect=1)
    source = str(root / "examples" / "invoice_processing" / "workflow.json")
    shown = genii("import", source)
    saved = next(w.rstrip(",") for w in shown.split() if w.startswith("aut_"))
    assert "Highest level" in shown and "waiting for you to approve it" in shown
    assert "plan" in genii("run", saved, "-f", "folder=invoices", expect=1)
    done = genii("run", saved, "--approve-plan", "-f", "folder=invoices")
    assert "Completed" in done
    genii("export", saved, "mine.json")
    assert json.loads((tmp_path / "mine.json").read_text())["name"] == "Invoice processing"
    (tmp_path / "broken.json").write_text('{"nodes": 1}')
    assert "is not a workflow" in genii("import", "broken.json", expect=1)


@pytest.mark.parametrize("kind", ["forms", "sales", "customer"])
def test_sample_files_are_written(genii: Any, tmp_path: Path, kind: str) -> None:
    genii("samples", kind, kind)
    assert len(list((tmp_path / kind).iterdir())) == 3


def test_keys_in_the_env_file_reach_the_libraries_that_read_them(tmp_path: Path) -> None:
    (tmp_path / ".env").write_text("GENII_HOME=here\nGEMINI_API_KEY=from-file\nMESH_TOKEN=from-file\n")
    code = (
        "import os; from genii_automater.config import get_settings; s = get_settings();"
        "print(s.home, os.environ['GEMINI_API_KEY'], os.environ['MESH_TOKEN'], 'GENII_HOME' in os.environ)"
    )
    env = {"PATH": os.environ["PATH"], "MESH_TOKEN": "already-set"}
    done = subprocess.run([sys.executable, "-c", code], cwd=tmp_path, env=env, capture_output=True, text=True)
    assert done.stdout.split() == ["here", "from-file", "already-set", "False"], done.stderr


def test_an_answer_that_does_not_fit_is_asked_for_again(monkeypatch: pytest.MonkeyPatch, capsys: Any) -> None:
    typed = iter(["yes", "", "31 March 2027", ""])
    monkeypatch.setattr("click.prompt", lambda *_a, **_k: next(typed))
    monkeypatch.setattr("click.confirm", lambda *_a, **_k: False)
    fields = [
        {
            "name": "expiry",
            "label": "Insurance expiry",
            "type": "date",
            "required": True,
            "reason": "not in the source",
        },
        {"name": "website", "label": "Website", "type": "text", "required": False},
    ]
    assert ask_questions({"fields": fields}) == (True, "", {"expiry": "31 March 2027"})
    assert "enter a date" in capsys.readouterr().out
