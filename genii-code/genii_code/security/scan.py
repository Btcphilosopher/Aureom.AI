"""Static security checks over the project's own files, plus installed scanners.

The built-in rules are few and specific: each names a construct that is dangerous in that form, and says
what to do instead. They find known patterns, not every vulnerability, and the report says so.
"""

from __future__ import annotations

import ast
import json
import math
import re
import shutil
from collections import Counter
from collections.abc import Iterator

from genii_code.core.models import Model, Phase
from genii_code.editor.symbols import language_of
from genii_code.execution.builder import Builder
from genii_code.project.project import Project
from genii_code.project.workspace import Workspace, WorkspaceError


class Finding(Model):
    rule: str
    severity: str  # critical | high | medium | low
    title: str
    path: str
    line: int
    advice: str
    #: The offending line, with secrets masked.
    excerpt: str = ""
    tool: str = "genii"


SECRETS = [
    ("aws-access-key", r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), ("github-token", r"\bgh[pousr]_[A-Za-z0-9]{36,}\b|\bgithub_pat_[A-Za-z0-9_]{60,}\b"),
    ("anthropic-key", r"\bsk-ant-[A-Za-z0-9_-]{20,}"), ("openai-key", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{32,}\b"), ("google-key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("slack-token", r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), ("stripe-key", r"\b[sr]k_live_[A-Za-z0-9]{20,}"), ("private-key", r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----"),
    ("jwt", r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), ("url-password", r"\b[a-z][a-z0-9+]*://[^\s/:@'\"]+:(?P<value>[^\s/@'\"${}<>]{3,})@"),
]  # fmt: skip
_ASSIGNED = re.compile(r"(?i)\b(?:password|passwd|secret|api_?key|access_?token|auth_?token|private_?key)\b\s*[:=]\s*[\"'](?P<value>[^\"'\s]{8,})[\"']")
_PLACEHOLDER = re.compile(r"(?i)example|placeholder|change.?me|your[_-]|dummy|xxx|test|<|\$\{|\*\*\*|password|secret")

#: (rule, severity, languages, pattern, title, advice)
PATTERNS = [
    ("c-unbounded-copy", "high", {"c", "cpp"}, r"\b(?:gets|strcpy|strcat|sprintf|vsprintf)\s*\(", "Copy without a length limit", "Use the bounded version and check for truncation."),
    ("c-scanf-string", "high", {"c", "cpp"}, r"\bf?scanf\s*\([^;]*\"[^\"]*%s", "Unbounded %s in scanf", "Give a maximum width."),
    ("c-format-string", "high", {"c", "cpp"}, r"\bprintf\s*\(\s*[A-Za-z_]\w*\s*\)", "Variable used as a format string", "Write printf(\"%s\", text)."),
    ("c-shell", "medium", {"c", "cpp"}, r"\b(?:system|popen)\s*\(", "Command run through a shell", "Use execve with a fixed program and separate arguments."),
    ("js-eval", "high", {"javascript", "typescript"}, r"\beval\s*\(|\bnew Function\s*\(", "Code built at run time", "Parse the data instead of evaluating it."),
    ("js-inner-html", "medium", {"javascript", "typescript"}, r"\.innerHTML\s*=(?!\s*[\"'`][^$]*[\"'`]\s*;)|dangerouslySetInnerHTML", "HTML inserted without escaping", "Use textContent, or sanitise the HTML."),
    ("js-shell", "medium", {"javascript", "typescript"}, r"\bchild_process\b.*\bexec\s*\(|\bexecSync\s*\(\s*`", "Command run through a shell", "Use execFile with separate arguments."),
    ("jvm-sql", "high", {"java", "kotlin"}, r"(?i)(?:executeQuery|executeUpdate|prepareStatement|rawQuery)\s*\(\s*(?:\"[^\"]*\"\s*\+|\"[^\"]*\$)", "SQL assembled from strings", "Use placeholders and bind the values."),
    ("jvm-weak-random", "low", {"java"}, r"\bnew Random\s*\(", "Predictable random numbers", "Use SecureRandom when the value protects something."),
    ("tls-off", "high", {"javascript", "typescript", "go", "java", "kotlin"}, r"rejectUnauthorized\s*:\s*false|InsecureSkipVerify\s*:\s*true|ALLOW_ALL_HOSTNAME", "Certificate checks are switched off", "Trust the right certificate authority instead."),
    ("shell-pipe", "medium", {"bash"}, r"\b(?:curl|wget)\b[^|\n]*\|\s*(?:sudo\s+)?(?:ba)?sh\b", "Downloaded script run without checking it", "Download, verify a checksum, then run."),
    ("php-input-sql", "high", {"php"}, r"(?i)(?:mysqli?_query|->query)\s*\([^;]*\$_(?:GET|POST|REQUEST)", "Request data placed in SQL", "Use prepared statements."),
]  # fmt: skip
_COMPILED = [(rule, severity, languages, re.compile(pattern), title, advice) for rule, severity, languages, pattern, title, advice in PATTERNS]
RANK = {"critical": 0, "high": 1, "medium": 2, "low": 3}


def entropy(text: str) -> float:
    counts = Counter(text)
    return -sum(n / len(text) * math.log2(n / len(text)) for n in counts.values())


def mask(line: str, value: str) -> str:
    return line.replace(value, f"{value[:4]}…(masked)")


def scan_files(workspace: Workspace) -> list[Finding]:
    findings: list[Finding] = []
    for path in workspace.files():
        if path.startswith(".genii/"):
            continue
        try:
            text = workspace.read(path)
        except WorkspaceError:
            continue
        if workspace.is_secret(path):
            findings.append(Finding(rule="secret-file", severity="high", title="Credentials file inside the repository", path=path, line=1, advice="Remove it from the repository and its history, and list it in .gitignore."))
        findings += _secrets(path, text)
        language = language_of(path)
        if language == "python":
            findings += _python(path, text)
        for number, line in enumerate(text.splitlines(), 1):
            for rule, severity, languages, pattern, title, advice in _COMPILED:
                if language in languages and pattern.search(line) and not re.match(r"\s*(?://|\*|/\*|#(?!include))", line):
                    findings.append(Finding(rule=rule, severity=severity, title=title, path=path, line=number, advice=advice, excerpt=line.strip()[:200]))
    return sorted(findings, key=lambda f: (RANK[f.severity], f.path, f.line))


def _secrets(path: str, text: str) -> Iterator[Finding]:
    advice = "Revoke it, remove it from the repository and its history, and read it from the environment."
    for number, line in enumerate(text.splitlines(), 1):
        for rule, pattern in SECRETS:
            m = re.search(pattern, line)
            if m:
                value = m.groupdict().get("value") or m.group(0)
                if rule == "url-password" and _PLACEHOLDER.search(value):
                    continue
                yield Finding(rule=rule, severity="critical", title="Credential in the source", path=path, line=number, advice=advice, excerpt=mask(line.strip(), value)[:200])
                break
        else:
            m = _ASSIGNED.search(line)
            if m and not _PLACEHOLDER.search(m["value"]) and entropy(m["value"]) > 3:
                yield Finding(rule="assigned-secret", severity="high", title="Value that looks like a credential", path=path, line=number, advice=advice, excerpt=mask(line.strip(), m["value"])[:200])


def _name(node: ast.AST) -> str:
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    return ".".join(reversed([*parts, node.id])) if isinstance(node, ast.Name) else ".".join(reversed(parts))


def _python(path: str, text: str) -> Iterator[Finding]:
    try:
        tree = ast.parse(text)
    except (SyntaxError, ValueError):
        return
    lines = text.splitlines()

    def found(node: ast.AST, rule: str, severity: str, title: str, advice: str) -> Finding:
        line = getattr(node, "lineno", 1)
        return Finding(rule=rule, severity=severity, title=title, path=path, line=line, advice=advice, excerpt=lines[line - 1].strip()[:200] if line <= len(lines) else "")

    def is_true(call: ast.Call, name: str, value: object = True) -> bool:
        return any(k.arg == name and isinstance(k.value, ast.Constant) and k.value.value is value for k in call.keywords)

    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        name = _name(node.func)
        dynamic = bool(node.args) and not isinstance(node.args[0], ast.Constant)
        if name in ("eval", "exec") and dynamic:
            yield found(node, "py-eval", "high", "Code built at run time", "Parse the data instead, for example with ast.literal_eval or json.")
        elif name in ("pickle.load", "pickle.loads", "marshal.loads", "shelve.open", "dill.loads"):
            yield found(node, "py-pickle", "high", "Unpickling runs code from the data", "Use JSON or another data-only format for anything received from outside.")
        elif name == "yaml.load" and not any(k.arg == "Loader" for k in node.keywords) and len(node.args) < 2:
            yield found(node, "py-yaml", "high", "yaml.load can create arbitrary objects", "Use yaml.safe_load.")
        elif name in ("os.system", "os.popen") or (name.startswith("subprocess.") and is_true(node, "shell")):
            yield found(node, "py-shell", "high" if dynamic else "low", "Command run through a shell", "Pass a list of arguments and leave shell=False.")
        elif is_true(node, "verify", False):
            yield found(node, "py-tls-off", "high", "Certificate checks are switched off", "Trust the right certificate authority instead.")
        elif name in ("hashlib.md5", "hashlib.sha1") and not is_true(node, "usedforsecurity", False):
            yield found(node, "py-weak-hash", "low", "Hash that no longer resists attacks", "Use SHA-256, or state usedforsecurity=False.")
        elif name == "tempfile.mktemp":
            yield found(node, "py-mktemp", "medium", "Another process can take the name first", "Use NamedTemporaryFile or mkstemp.")
        elif name.rsplit(".", 1)[-1] in ("execute", "executemany", "executescript") and node.args and _assembled_sql(node.args[0]):
            yield found(node, "py-sql", "medium", "SQL assembled from strings", "Pass values as parameters. Where a name must vary, take it from a fixed list.")
        elif is_true(node, "debug") and name.endswith(".run"):
            yield found(node, "py-debug", "medium", "Debug mode allows running code over HTTP", "Read the setting from the environment and default to off.")


def _assembled_sql(node: ast.AST) -> bool:
    if isinstance(node, ast.JoinedStr):
        text = "".join(str(v.value) for v in node.values if isinstance(v, ast.Constant))
        return any(isinstance(v, ast.FormattedValue) for v in node.values) and bool(re.search(r"(?i)\b(?:select|insert|update|delete|drop)\b", text))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add | ast.Mod):
        return any(isinstance(n, ast.Constant) and isinstance(n.value, str) and re.search(r"(?i)\b(?:select|insert|update|delete|drop)\b", n.value) for n in ast.walk(node))
    return isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "format" and _assembled_sql(ast.BinOp(node.func.value, ast.Add(), ast.Constant("")))


# --------------------------------------------------------------------------- known vulnerabilities


def audit_dependencies(project: Project, builder: Builder) -> list[dict]:
    """Ask each ecosystem's own audit tool. These send package names and versions to public databases."""
    results = []
    for component in project.manifest.components:
        tool, command = {
            "python": ("pip-audit", "pip-audit --local --format json --progress-spinner off"),
            "rust": ("cargo-audit", f"cargo audit --json --file {component.path}/Cargo.lock"),
            "typescript": ("npm", f"npm --prefix {component.path} audit --json"),
            "javascript": ("npm", f"npm --prefix {component.path} audit --json"),
        }.get(component.language, (None, None))
        if tool is None or command is None:
            results.append({"component": component.name, "tool": None, "status": "not_checked", "detail": f"No audit tool is integrated for {component.language}."})
            continue
        if not shutil.which(tool) and not (project.cache / "venv" / "bin" / tool).exists():
            results.append({"component": component.name, "tool": tool, "status": "not_checked", "detail": f"{tool} is not installed."})
            continue
        record = project.sandbox.run(command, phase=Phase.LINT, network=True, component=component.name)
        builder.emit("exec.finished", component=component.name, phase="audit", record=record)
        results.append({"component": component.name, "tool": tool, **_audit_result(tool, record.output)})
    return results


def _audit_result(tool: str, output: str) -> dict:
    start = output.find("{")
    try:
        data = json.loads(output[start : output.rfind("}") + 1]) if start >= 0 else {}
    except json.JSONDecodeError:
        data = {}
    if tool == "pip-audit" and "dependencies" in data:
        found = [{"package": d["name"], "version": d.get("version"), "id": v["id"], "fixed_in": v.get("fix_versions", [])} for d in data["dependencies"] for v in d.get("vulns", [])]
    elif tool == "cargo-audit" and "vulnerabilities" in data:
        found = [{"package": v["package"]["name"], "version": v["package"]["version"], "id": v["advisory"]["id"], "fixed_in": v["versions"]["patched"]} for v in data["vulnerabilities"]["list"]]
    elif tool == "npm" and "vulnerabilities" in data:
        found = [{"package": name, "version": v.get("range"), "id": v.get("severity"), "fixed_in": [str(v.get("fixAvailable"))]} for name, v in data["vulnerabilities"].items()]
    else:
        return {"status": "failed", "detail": output.strip()[-300:] or "The tool printed nothing."}
    return {"status": "vulnerable" if found else "clean", "vulnerabilities": found}
