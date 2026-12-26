"""Fast symbol index for navigation, repository maps and change summaries.

Python is parsed with its own AST. Other languages use declaration patterns, which find definitions
but do not resolve references; precise navigation comes from the language server when one is installed.
"""

from __future__ import annotations

import ast
import re
from dataclasses import dataclass

from genii_code.execution.toolchains import for_path


@dataclass(frozen=True)
class Symbol:
    name: str
    kind: str
    line: int
    container: str = ""

    @property
    def qualified(self) -> str:
        return f"{self.container}.{self.name}" if self.container else self.name


_NAME = r"(?P<name>[A-Za-z_]\w*)"
_PATTERNS: dict[str, list[tuple[str, str]]] = {
    "rust": [("function", rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:const\s+|async\s+|unsafe\s+|extern\s+\"C\"\s+)*fn\s+{_NAME}"),
             ("type", rf"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:struct|enum|trait|type|union)\s+{_NAME}")],
    "kotlin": [("type", rf"^\s*(?:(?:public|private|internal|protected|data|sealed|abstract|open|enum|value|annotation)\s+)*(?:class|interface|object)\s+{_NAME}"),
               ("function", rf"^\s*(?:(?:public|private|internal|protected|override|suspend|inline|operator|open|abstract)\s+)*fun\s+(?:<[^>]+>\s*)?(?:[\w.<>?]+\.)?{_NAME}\s*\(")],
    "java": [("type", rf"^\s*(?:(?:public|private|protected|static|final|abstract|sealed)\s+)*(?:class|interface|enum|record)\s+{_NAME}"),
             ("function", rf"^\s*(?:(?:public|private|protected|static|final|abstract|synchronized)\s+)+[\w<>\[\], ?.]+\s+{_NAME}\s*\(")],
    "javascript": [("function", rf"^\s*(?:export\s+)?(?:default\s+)?(?:async\s+)?function\s*\*?\s*{_NAME}"),
                   ("type", rf"^\s*(?:export\s+)?(?:default\s+)?(?:abstract\s+)?class\s+{_NAME}"),
                   ("function", rf"^(?:export\s+)?const\s+{_NAME}\s*(?::[^=]+)?=\s*(?:async\s*)?(?:\([^)]*\)|\w+)\s*(?::[^=]+)?=>"),
                   ("type", rf"^\s*(?:export\s+)?(?:interface|type|enum)\s+{_NAME}")],
    "go": [("function", rf"^func\s+(?:\([^)]*\)\s*)?{_NAME}\s*[\[(]"), ("type", rf"^type\s+{_NAME}\s")],
    "c": [("type", rf"^\s*(?:typedef\s+)?(?:struct|enum|union|class)\s+{_NAME}\s*(?::[^;]*)?\{{"),
          ("function", rf"^(?!\s*(?:return|else|typedef|static_assert|if|for|while|switch)\b)[A-Za-z_][\w\s*&:<>,]*?[\s*&]{_NAME}\s*\([^;{{]*\)\s*(?:const\s*)?(?:noexcept\s*)?\{{")],
    "r": [("function", r"^\s*(?P<name>[A-Za-z.][\w.]*)\s*(?:<-|=)\s*function\s*\(")],
    "sql": [("table", r"(?i)^\s*CREATE\s+(?:TEMP\w*\s+)?TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?(?P<name>\w+)"),
            ("index", r"(?i)^\s*CREATE\s+(?:UNIQUE\s+)?INDEX\s+(?:IF\s+NOT\s+EXISTS\s+)?\"?(?P<name>\w+)"),
            ("view", r"(?i)^\s*CREATE\s+(?:OR\s+REPLACE\s+)?VIEW\s+\"?(?P<name>\w+)")],
    "systemverilog": [("module", rf"^\s*(?:module|interface|package|class)\s+(?:automatic\s+)?{_NAME}"),
                      ("function", rf"^\s*(?:function|task)\s+(?:automatic\s+)?(?:[\w\[\]:\s]+\s+)?{_NAME}\s*[(;]")],
    "ruby": [("function", rf"^\s*def\s+(?:self\.)?{_NAME}"), ("type", rf"^\s*(?:class|module)\s+{_NAME}")],
    "lua": [("function", r"^\s*(?:local\s+)?function\s+(?P<name>[\w.:]+)\s*\(")],
    "php": [("function", rf"^\s*(?:(?:public|private|protected|static|final|abstract)\s+)*function\s+&?{_NAME}"), ("type", rf"^\s*(?:final\s+|abstract\s+)?(?:class|interface|trait|enum)\s+{_NAME}")],
    "bash": [("function", r"^\s*(?:function\s+)?(?P<name>[\w-]+)\s*\(\)\s*\{")],
}  # fmt: skip
_PATTERNS["typescript"] = _PATTERNS["javascript"]
_PATTERNS["cpp"] = _PATTERNS["c"]
_COMPILED = {language: [(kind, re.compile(p)) for kind, p in patterns] for language, patterns in _PATTERNS.items()}


def language_of(path: str) -> str | None:
    toolchain = for_path(path)
    return toolchain.id if toolchain else None


def extract(path: str, text: str) -> list[Symbol]:
    toolchain = for_path(path)
    if toolchain is None:
        return []
    if toolchain.id == "python":
        return _python(text)
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for kind, pattern in _COMPILED.get(toolchain.id, ()):
            match = pattern.search(line)
            if match:
                found.append(Symbol(match.group("name"), kind, number))
                break
    return found


def _python(text: str) -> list[Symbol]:
    try:
        tree = ast.parse(text)
    except SyntaxError:
        return []
    found: list[Symbol] = []

    def visit(node: ast.AST, container: str) -> None:
        for child in ast.iter_child_nodes(node):
            if isinstance(child, ast.FunctionDef | ast.AsyncFunctionDef):
                found.append(Symbol(child.name, "method" if container else "function", child.lineno, container))
            elif isinstance(child, ast.ClassDef):
                found.append(Symbol(child.name, "type", child.lineno, container))
                visit(child, f"{container}.{child.name}".lstrip("."))

    visit(tree, "")
    return found
