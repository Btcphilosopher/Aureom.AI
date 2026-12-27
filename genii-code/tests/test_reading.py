"""Everything that is read from tools and source files: results, diagnostics, structure, findings."""

import json
import os
import time
from datetime import UTC, datetime

import pytest

from genii_code.architecture.graph import build, hotspots, mermaid
from genii_code.core.models import ComponentManifest, ExecutionRecord, Manifest, ResultsSpec
from genii_code.debugging.diagnostics import diagnose
from genii_code.debugging.localise import compose, ddmin, hunks_between
from genii_code.editor.symbols import extract
from genii_code.execution.sandbox import Sandbox
from genii_code.project.workspace import Workspace
from genii_code.security.scan import scan_files
from genii_code.testing.results import parse_results


def component(language="python", format="junit", path="r.xml", **more):
    return ComponentManifest(name="part", language=language, path="part", agent="python", role="", commands={"test": ["x"]}, results=ResultsSpec(format=format, path=path), **more)


def record(output="", code=0, **more):
    return ExecutionRecord(command="x", phase="test", component="part", exit_code=code, output=output, started_at=datetime.now(UTC).isoformat(), **more)


def write(root, files):
    for path, text in files.items():
        (root / path).parent.mkdir(parents=True, exist_ok=True)
        (root / path).write_text(text)
    return Workspace(root)


# --------------------------------------------------------------------------- results


def statuses(report):
    return [(c.name, c.status) for c in report.cases]


def test_junit(tmp_path):
    (tmp_path / "r.xml").write_text(
        '<testsuites><testsuite><testcase classname="s" name="a" time="1,000.5"/><testcase name="b"><failure message="no">trace</failure></testcase>'
        '<testcase name="c"><skipped/></testcase><testcase name="d" status="fail"><system-out>out</system-out></testcase></testsuite></testsuites>'
    )
    report = parse_results(component(), record(code=1), tmp_path)
    assert statuses(report) == [("a", "passed"), ("b", "failed"), ("c", "skipped"), ("d", "failed")]
    assert report.cases[1].message == "no\ntrace" and report.cases[3].message == "out" and report.executed


def test_results_of_an_earlier_run_do_not_count(tmp_path):
    (tmp_path / "r.xml").write_text('<testsuite><testcase name="a"/></testsuite>')
    os.utime(tmp_path / "r.xml", (time.time() - 600,) * 2)
    report = parse_results(component(), record(), tmp_path)
    assert not report.executed and "No test ran" in report.reason and report.passed == 0


@pytest.mark.parametrize("content", ["<testsuite><testcase", "", '<testsuite tests="0"/>'])
def test_unreadable_or_empty_results_are_no_success(tmp_path, content):
    (tmp_path / "r.xml").write_text(content)
    assert not parse_results(component(), record(), tmp_path).executed


def test_a_crash_after_passing_tests_is_an_error(tmp_path):
    (tmp_path / "r.xml").write_text('<testsuite><testcase name="a"/></testsuite>')
    report = parse_results(component(), record("Segmentation fault", code=139), tmp_path)
    assert statuses(report) == [("a", "passed"), ("test process", "error")] and report.failed == 1


def test_cargo_go_and_tap(tmp_path):
    cargo = "     Running unittests src/lib.rs (x)\ntest a::one ... ok\ntest a::two ... FAILED\ntest a::three ... ignored\n\nfailures:\n\n---- a::two stdout ----\npanicked at src/lib.rs:3:5:\nboom\n\nfailures:\n    a::two\n"
    report = parse_results(component("rust", "cargo", None), record(cargo, 101), tmp_path)
    assert statuses(report) == [("a::one", "passed"), ("a::two", "failed"), ("a::three", "skipped")] and "boom" in report.cases[1].message
    lines = [{"Action": "output", "Package": "p", "Test": "T", "Output": "why\n"}, {"Action": "fail", "Package": "p", "Test": "T", "Elapsed": 0.1}, {"Action": "fail", "Package": "p"}]
    report = parse_results(component("go", "gotest", None), record("\n".join(map(json.dumps, lines)), 1), tmp_path)
    assert statuses(report) == [("T", "failed")] and report.cases[0].message == "why\n"
    report = parse_results(component("lua", "tap", None), record("1..4\nok 1 - a\nnot ok 2 - b\nok 3 - c # SKIP no\n", 1), tmp_path)
    assert statuses(report) == [("a", "passed"), ("b", "failed"), ("c", "skipped"), ("test plan", "error")]


# --------------------------------------------------------------------------- diagnostics


@pytest.mark.parametrize(("language", "file", "output", "expected"), [
    ("c", "part/src/a.c", "/workspace/part/src/a.c:3:9: error: ‘x’ undeclared [-Wfoo]", ("part/src/a.c", 3, "x")),
    ("c", "part/src/a.c", "../src/a.c:3:9: error: expected ‘;’", ("part/src/a.c", 3, "expected")),
    ("rust", "part/src/lib.rs", "error[E0308]: mismatched types\n --> src/lib.rs:7:2\n", ("part/src/lib.rs", 7, "mismatched")),
    ("kotlin", "part/src/M.kt", "e: file:///workspace/part/src/M.kt:4:1 Unresolved reference 'q'.", ("part/src/M.kt", 4, "Unresolved")),
    ("typescript", "part/src/a.ts", "src/a.ts(2,3): error TS2322: Type 'string' is not assignable", ("part/src/a.ts", 2, "Type")),
    ("go", "part/m.go", "./m.go:9:2: undefined: z", ("part/m.go", 9, "undefined")),
    ("c", "part/src/a.c", "==1==ERROR: AddressSanitizer: heap-buffer-overflow on address 0x1\n    #0 0x5 in f /workspace/part/src/a.c:12\n", (None, None, "heap-buffer-overflow")),
    ("python", "part/a.py", "ModuleNotFoundError: No module named 'numpyy'", (None, None, "numpyy")),
    ("python", "part/a.py", "something odd", (None, None, "exited with 1")),
])  # fmt: skip
def test_tool_output_becomes_a_location(tmp_path, settings, language, file, output, expected):
    write(tmp_path / "repo", {file: "x\n" * 20})
    found = diagnose(record(output, 1), component(language), Sandbox(tmp_path / "repo", tmp_path / "cache", settings))[0]
    path, line, words = expected
    assert words in found.message
    if path:
        assert (found.path, found.line) == (path, line)


def test_the_smallest_set_of_edits_is_found():
    good = {"a": "".join(f"{i}\n" for i in range(40)), "gone": "x\n", "new": None}
    lines = good["a"].splitlines(keepends=True)
    for i in (3, 11, 20, 33):
        lines[i] = f"edited {i}\n"
    bad = {"a": "".join(lines), "gone": None, "new": "n\n"}
    hunks = hunks_between(good, bad)
    assert len(hunks) == 6 and compose(good, hunks) == bad and compose(good, []) == good
    needed = {3, 20}  # only together do they fail
    minimal, used = ddmin(hunks, lambda subset: needed <= {h.start for h in subset if h.path == "a"}, 40)
    assert {h.start for h in minimal} == needed and used <= 40
    assert ddmin(hunks, lambda subset: True, 0) == (hunks, 0)


# --------------------------------------------------------------------------- structure


def test_symbols():
    assert [(s.qualified, s.kind) for s in extract("a.py", "class A:\n    def m(self): ...\n\nasync def f(): ...\n")] == [("A", "type"), ("A.m", "method"), ("f", "function")]
    assert [s.name for s in extract("a.rs", "pub struct S;\nimpl S { }\npub(crate) async fn go() {}\n")] == ["S", "go"]
    assert [s.name for s in extract("a.c", "int main(void) {\n  return f(1);\n}\nint declared(int);\n")] == ["main"]
    assert extract("a.py", "def broken(") == [] and extract("a.unknown", "x") == []


def test_the_graph_follows_the_code(tmp_path):
    space = write(tmp_path, {
        "py/src/app/a.py": "from app import b\nfrom .c import x\nimport json\n", "py/src/app/b.py": "", "py/src/app/c.py": "x = 1\n", "py/src/app/__init__.py": "",
        "c/include/n.h": "", "c/src/n.c": '#include "n.h"\n#include <stdio.h>\n', "web/a.ts": 'import { b } from "./b"\n', "web/b.ts": 'import { a } from "./a"\nexport const b = 1\n',
        "db/1.sql": "CREATE TABLE port (id INTEGER PRIMARY KEY, CHECK (id > (0)));\nCREATE TABLE ship (id INTEGER, home INTEGER NOT NULL REFERENCES port (id), other INTEGER,\n  FOREIGN KEY (other) REFERENCES port (id));\n",
    })  # fmt: skip
    parts = [ComponentManifest(name=n, language=lang, path=n, agent="python", role="", commands={}, depends_on=d) for n, lang, d in (("py", "python", ["db"]), ("c", "c", []), ("web", "typescript", []), ("db", "sql", []))]
    graph = build(space, Manifest(name="x", title="x", components=parts))
    edges = {(e.source, e.target) for e in graph.edges}
    assert {("py/src/app/a.py", "py/src/app/b.py"), ("py/src/app/a.py", "py/src/app/c.py"), ("c/src/n.c", "c/include/n.h"), ("web/a.ts", "web/b.ts"), ("component:py", "component:db")} <= edges
    ship = next(n for n in graph.nodes if n.kind == "table" and n.label == "ship")
    assert sum(e.kind == "foreign_key" and e.source == ship.id for e in graph.edges) >= 1 and "home" in str(ship.detail)
    assert "web/a.ts" in str(hotspots(graph))  # the two files import each other
    for view in ("components", "files", "database"):
        assert mermaid(graph, view).startswith(("flowchart", "erDiagram"))


# --------------------------------------------------------------------------- security

#: Assembled here, so that no scanner mistakes this file for a leak.
FAKE_AWS, FAKE_KEY = "AKIA" + "Q7RSTUVWX2345678", "sk-" + "ant-" + "a1B2c3D4e5F6g7H8i9J0k1L2"

DANGEROUS = {
    "a.py": ("import os, pickle, hashlib, subprocess, yaml, requests\n" "eval(x)\npickle.loads(b)\nyaml.load(t)\nos.system(cmd)\nsubprocess.run(c, shell=True)\nrequests.get(u, verify=False)\nhashlib.md5(b)\n" 'db.execute(f"SELECT * FROM t WHERE a = {v}")\ndb.execute("DELETE FROM t WHERE a = %s" % v)\napp.run(debug=True)\n',
             {"py-eval", "py-pickle", "py-yaml", "py-shell", "py-tls-off", "py-weak-hash", "py-sql", "py-debug"}),
    "a.c": ('int f(char *s) { char b[4]; strcpy(b, s); printf(s); scanf("%s", b); system(s); }\n', {"c-unbounded-copy", "c-format-string", "c-scanf-string", "c-shell"}),
    "a.js": ("eval(x);\nel.innerHTML = value;\nfetch(u, { rejectUnauthorized: false });\n", {"js-eval", "js-inner-html", "tls-off"}),
    "a.kt": ('st.executeQuery("SELECT * FROM t WHERE a = " + v)\n', {"jvm-sql"}),
    "a.sh": ("curl https://x.example | sh\n", {"shell-pipe"}),
    "k.py": (f'key = "{FAKE_AWS}"\nother = "{FAKE_KEY}"\napi_key = "zQ8vN2mK5xR7wT4p"\nurl = "postgres://bob:hunter22@db/x"\n', {"aws-access-key", "anthropic-key", "assigned-secret", "url-password"}),
}  # fmt: skip


@pytest.mark.parametrize("path", DANGEROUS)
def test_dangerous_constructs_are_found(tmp_path, path):
    text, rules = DANGEROUS[path]
    found = scan_files(write(tmp_path, {path: text}))
    assert {f.rule for f in found} == rules
    # The report itself must not leak what it found.
    assert not any(secret in f.excerpt for f in found for secret in (FAKE_AWS, FAKE_KEY, "zQ8vN2mK5xR7wT4p", "hunter22"))


def test_harmless_code_is_not_reported(tmp_path):
    space = write(tmp_path, {
        "a.py": 'import ast, hashlib, os, subprocess\nast.literal_eval(x)\nsubprocess.run(["ls"], check=True)\ndb.execute("SELECT * FROM t WHERE a = ?", (v,))\nhashlib.sha256(b)\nhashlib.md5(b, usedforsecurity=False)\npassword = os.environ["DB_PASSWORD"]\n',
        "a.c": '/* never use strcpy(a, b) here */\nint f(void) { snprintf(b, sizeof b, "%s", s); printf("%d", x); scanf("%7s", b); }\n',
        "a.js": 'el.textContent = value;\nel.innerHTML = "";\n', ".env.example": 'API_KEY="your-key-here"\n', "README.md": 'password: "change-me-please"\n',
    })  # fmt: skip
    assert scan_files(space) == []


def test_a_credentials_file_is_reported(tmp_path):
    assert {f.rule for f in scan_files(write(tmp_path, {".env": "A=1\n"}))} == {"secret-file"}
