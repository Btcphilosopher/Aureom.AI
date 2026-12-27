"""Turn what a test runner wrote into TestCases.

Each parser reads the runner's own machine-readable output. When a runner fails before reporting any
test, the report says so instead of looking like an empty success.
"""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

from genii_code.core.models import ComponentManifest, ExecutionRecord, TestCase, TestReport


def parse_results(component: ComponentManifest, record: ExecutionRecord, repo: Path) -> TestReport:
    report = TestReport(component=component.name, execution_id=record.id)
    spec = component.results
    if spec is None:
        report.executed = False
        report.reason = "The component declares no machine-readable test results."
        return report
    try:
        if spec.format == "junit":
            report.cases = _junit(repo / (spec.path or ""), record)
        elif spec.format == "testthat":
            report.cases = _testthat(repo / (spec.path or ""), record, component.path)
        elif spec.format == "cargo":
            report.cases = _cargo(record.output)
        elif spec.format == "gotest":
            report.cases = _gotest(record.output)
        else:
            report.cases = _tap(record.output)
    except (OSError, ValueError, ET.ParseError) as exc:
        report.reason = f"Test results could not be read: {exc}"
    if not report.cases:
        report.executed = False
        what = f"was stopped ({record.killed})" if record.killed else f"exited with {record.exit_code}"
        report.reason = report.reason or f"No test ran: the command {what} before reporting any result."
    elif not record.ok and report.failed == 0:
        # A crash after the last reported test must not read as success.
        what = f"stopped: {record.killed}" if record.killed else f"exit code {record.exit_code}"
        report.cases.append(TestCase(name="test process", status="error", message=f"The test process did not finish cleanly ({what}).\n{record.output[-2000:]}"))
    return report


def _fresh(path: Path, record: ExecutionRecord) -> bool:
    """Reject result files left behind by an earlier run."""
    from datetime import datetime

    return path.stat().st_mtime >= datetime.fromisoformat(record.started_at).timestamp() - 1


def _junit(path: Path, record: ExecutionRecord) -> list[TestCase]:
    files = sorted(path.glob("*.xml")) if path.is_dir() else [path] if path.is_file() else []
    cases: list[TestCase] = []
    for file in files:
        if not _fresh(file, record):
            continue
        root = ET.parse(file).getroot()  # noqa: S314 - produced locally, and ElementTree resolves no external entities
        for case in root.iter("testcase"):
            status, message = "passed", ""
            for tag, value in (("failure", "failed"), ("error", "error"), ("skipped", "skipped")):
                node = case.find(tag)
                if node is not None:
                    status, message = value, "\n".join(filter(None, (node.get("message"), node.text))).strip()
                    break
            if case.get("status") == "fail" and status == "passed":
                status = "failed"
            if status == "failed" and not message:
                message = (case.findtext("system-out") or "").strip()
            cases.append(
                TestCase(
                    name=case.get("name") or "?", suite=case.get("classname") or "", file=case.get("file"),
                    status=status, seconds=float((case.get("time") or "0").replace(",", "")), message=message[:8000],
                )  # fmt: skip
            )
    return cases


def _testthat(path: Path, record: ExecutionRecord, component_path: str) -> list[TestCase]:
    if not path.is_file() or not _fresh(path, record):
        return []
    return [
        TestCase(name=row["name"], suite=row["file"], file=f"{component_path}/tests/testthat/{row['file']}",
                 status=row["status"], seconds=row.get("seconds") or 0.0, message=row.get("message") or "")
        for row in json.loads(path.read_text())
    ]  # fmt: skip


_CARGO_LINE = re.compile(r"^test (?P<name>.+?) \.\.\. (?P<status>ok|FAILED|ignored)", re.M)
_CARGO_BLOCK = re.compile(r"^---- (?P<name>\S.*?) stdout ----\n(?P<body>.*?)(?=^---- |^failures:|\Z)", re.M | re.S)
_CARGO_SUITE = re.compile(r"^\s+Running (?:unittests )?(?P<target>\S+)|^\s+Doc-tests (?P<doc>\S+)", re.M)


def _cargo(output: str) -> list[TestCase]:
    suites = [(m.start(), m.group("target") or f"doc-tests {m.group('doc')}") for m in _CARGO_SUITE.finditer(output)]
    messages = {m.group("name"): m.group("body").strip() for m in _CARGO_BLOCK.finditer(output)}
    status = {"ok": "passed", "FAILED": "failed", "ignored": "skipped"}
    cases = []
    for match in _CARGO_LINE.finditer(output):
        suite = next((name for start, name in reversed(suites) if start < match.start()), "")
        name = match.group("name")
        cases.append(TestCase(name=name, suite=suite, status=status[match.group("status")], message=messages.get(name, "")))
    return cases


def _gotest(output: str) -> list[TestCase]:
    cases: list[TestCase] = []
    text: dict[tuple[str, str], list[str]] = {}
    for line in output.splitlines():
        if not line.startswith("{"):
            continue
        event = json.loads(line)
        key = (event.get("Package", ""), event.get("Test", ""))
        if event["Action"] == "output":
            text.setdefault(key, []).append(event["Output"])
        elif event["Action"] in {"pass", "fail", "skip"} and key[1]:
            status = {"pass": "passed", "fail": "failed", "skip": "skipped"}[event["Action"]]
            message = "".join(text.get(key, [])) if status == "failed" else ""
            cases.append(TestCase(name=key[1], suite=key[0], status=status, seconds=event.get("Elapsed", 0.0), message=message))
    return cases


_TAP = re.compile(r"^(?P<bad>not )?ok(?: +(?P<number>\d+))?(?: +-? *(?P<name>[^#\n]*))?(?:# *(?P<directive>SKIP|TODO)\b.*)?$", re.M | re.I)
_TAP_PLAN = re.compile(r"^1\.\.(\d+)", re.M)


def _tap(output: str) -> list[TestCase]:
    cases = []
    for match in _TAP.finditer(output):
        skipped = (match.group("directive") or "").upper() == "SKIP"
        status = "skipped" if skipped else "failed" if match.group("bad") else "passed"
        cases.append(TestCase(name=(match.group("name") or f"test {match.group('number')}").strip(), status=status))
    plan = _TAP_PLAN.search(output)
    if plan and cases and len(cases) < int(plan.group(1)):
        cases.append(TestCase(name="test plan", status="error", message=f"{plan.group(1)} tests were planned, {len(cases)} reported."))
    return cases
