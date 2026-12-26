"""A map of the project, read from its source files each time it is asked for.

Edges between files come from imports and references found in the code; edges between components from the
manifest, supported by file-level edges where they exist. Nothing is drawn from the specification alone.
"""

from __future__ import annotations

import ast
import posixpath
import re
from collections import defaultdict
from dataclasses import asdict, dataclass, field

from genii_code.core.models import Manifest
from genii_code.editor.symbols import extract
from genii_code.execution.toolchains import for_path
from genii_code.project.workspace import Workspace, WorkspaceError


@dataclass
class Node:
    id: str
    label: str
    kind: str  # component | file | table | external
    parent: str | None = None
    language: str | None = None
    detail: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Edge:
    source: str
    target: str
    kind: str  # depends | imports | references | foreign_key | uses
    label: str = ""


@dataclass
class Graph:
    nodes: list[Node]
    edges: list[Edge]

    def view(self) -> dict:
        return {"nodes": [asdict(n) for n in self.nodes], "edges": [asdict(e) for e in self.edges]}


def build(workspace: Workspace, manifest: Manifest) -> Graph:
    texts: dict[str, str] = {}
    for path in workspace.files():
        if for_path(path) and not workspace.is_secret(path) and not path.startswith(".genii/"):
            try:
                texts[path] = workspace.read(path)
            except WorkspaceError:
                continue
    nodes = [Node(f"component:{c.name}", c.name, "component", language=c.language, detail={"role": c.role, "path": c.path, "agent": c.agent}) for c in manifest.components]
    edges = {Edge(f"component:{c.name}", f"component:{d}", "depends", c.interface.get(d, "")) for c in manifest.components for d in c.depends_on}
    owner = {}
    for path in texts:
        component = next((c for c in sorted(manifest.components, key=lambda c: -len(c.path)) if path.startswith(f"{c.path}/")), None)
        owner[path] = f"component:{component.name}" if component else None
    for path, text in texts.items():
        language = for_path(path)
        nodes.append(Node(path, path.rsplit("/", 1)[-1], "file", parent=owner[path], language=language.id if language else None, detail={"lines": text.count("\n") + 1, "test": is_test(path)}))
    edges |= _python(texts) | _rust(texts) | _jvm(texts) | _javascript(texts) | _includes(texts) | _go(texts)
    tables, links = _tables(texts)
    nodes += tables
    edges |= links
    known = {n.id for n in nodes}
    return Graph(nodes, sorted((e for e in edges if e.source in known and e.target in known and e.source != e.target), key=lambda e: (e.source, e.target, e.kind)))


def is_test(path: str) -> bool:
    return bool(re.search(r"(^|/)(tests?|testthat|tb)/|(^|/)test_|_test\.|Test\.", path))


# --------------------------------------------------------------------------- languages


def _python(texts: dict[str, str]) -> set[Edge]:
    modules = {}
    for path in texts:
        if path.endswith(".py"):
            parts = path[:-3].split("/")
            if parts[-1] == "__init__":
                parts.pop()
            for start in range(len(parts)):
                modules.setdefault(".".join(parts[start:]), path)
    edges = set()
    for path, text in texts.items():
        if not path.endswith(".py"):
            continue
        try:
            tree = ast.parse(text)
        except (SyntaxError, ValueError):
            continue
        package = path.split("/")[:-1]
        for node in ast.walk(tree):
            names = []
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                base = ".".join(package[: len(package) - node.level + 1]) if node.level else ""
                module = ".".join(filter(None, [base, node.module]))
                # "from package import module" points to the module when there is one.
                names = [f"{module}.{a.name}" if f"{module}.{a.name}" in modules else module for a in node.names]
            for name in names:
                target = modules.get(name)
                if target and target != path and "." in name + "." and _same_tree(path, target, name):
                    edges.add(Edge(path, target, "imports"))
    return edges


def _same_tree(path: str, target: str, name: str) -> bool:
    """A bare name such as `types` must not match a file in an unrelated folder."""
    return "." in name or target.rsplit("/", 1)[0].split("/")[0] == path.split("/")[0]


def _rust(texts: dict[str, str]) -> set[Edge]:
    edges = set()
    crates = {}
    for path in texts:
        if path.endswith("src/lib.rs"):
            root = path.removesuffix("lib.rs")
            crates[root] = {p.removeprefix(root).removesuffix(".rs").removesuffix("/mod").replace("/", "::"): p for p in texts if p.startswith(root) and p.endswith(".rs")}
    for path, text in texts.items():
        if not path.endswith(".rs"):
            continue
        for root, modules in crates.items():
            if not path.startswith(root.removesuffix("src/")):
                continue
            for name in set(re.findall(r"\bcrate::(\w+)", text)) | (set(re.findall(r"^(?:pub )?mod (\w+);", text, re.M)) if path.endswith("lib.rs") else set()):
                if name in modules and modules[name] != path:
                    edges.add(Edge(path, modules[name], "imports"))
            if not path.startswith(f"{root}") or "/bin/" in path:
                used = {name for block in re.findall(r"use \w+::\{?([^;]+);", text) for name in re.findall(r"\b(\w+)\b", block)}
                hits = [modules[n] for n in used if n in modules]
                edges |= {Edge(path, target, "imports") for target in hits or [f"{root}lib.rs"] if target != path}
    return edges


def _jvm(texts: dict[str, str]) -> set[Edge]:
    """Files of one package need no imports, so references are found by the names each file declares."""
    declared: dict[str, str] = {}
    for path, text in texts.items():
        if path.endswith((".kt", ".java")):
            for symbol in extract(path, text):
                if "." not in symbol.qualified and len(symbol.name) > 2:
                    declared.setdefault(symbol.name, path)
    edges = set()
    for path, text in texts.items():
        if path.endswith((".kt", ".java")):
            code = re.sub(r'"(?:\\.|[^"\\])*"|//[^\n]*|/\*.*?\*/', " ", text, flags=re.S)
            for name in set(re.findall(r"(?<![.\w])([A-Za-z_]\w+)", code)):
                target = declared.get(name)
                if target and target != path and target.split("/")[0] == path.split("/")[0]:
                    edges.add(Edge(path, target, "references"))
    return edges


def _javascript(texts: dict[str, str]) -> set[Edge]:
    edges = set()
    for path, text in texts.items():
        if not path.endswith((".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")):
            continue
        for target in re.findall(r"""(?:from|import|require\()\s*["'](\.[^"']+)["']""", text):
            base = posixpath.normpath(posixpath.join(posixpath.dirname(path), target))
            stem = re.sub(r"\.js$", "", base)
            for candidate in (base, *(stem + suffix for suffix in (".ts", ".tsx", ".js", ".jsx", "/index.ts", "/index.tsx", "/index.js"))):
                if candidate in texts:
                    edges.add(Edge(path, candidate, "imports"))
                    break
    return edges


def _includes(texts: dict[str, str]) -> set[Edge]:
    by_name = defaultdict(list)
    for path in texts:
        by_name[path.rsplit("/", 1)[-1]].append(path)
    edges = set()
    for path, text in texts.items():
        if path.endswith((".c", ".h", ".cpp", ".cc", ".hpp", ".hh", ".sv", ".svh")):
            for name in re.findall(r'^\s*[#`]include\s+["<]([^">]+)[">]', text, re.M):
                for target in by_name.get(name.rsplit("/", 1)[-1], []):
                    if target.endswith(name):
                        edges.add(Edge(path, target, "imports"))
    return edges


def _go(texts: dict[str, str]) -> set[Edge]:
    folders = defaultdict(list)
    for path in texts:
        if path.endswith(".go") and not path.endswith("_test.go"):
            folders[posixpath.dirname(path)].append(path)
    edges = set()
    for path, text in texts.items():
        if path.endswith(".go"):
            for name in re.findall(r'^\s*(?:import\s+)?(?:\w+\s+)?"([^"]+)"', text, re.M):
                for folder, files in folders.items():
                    if "/" in name and folder.endswith(name.split("/", 1)[1]):
                        edges.add(Edge(path, files[0], "imports"))
    return edges


# --------------------------------------------------------------------------- database


def _tables(texts: dict[str, str]) -> tuple[list[Node], set[Edge]]:
    """Tables and foreign keys from the CREATE and ALTER statements of the migrations."""
    nodes: dict[str, Node] = {}
    edges: set[Edge] = set()
    for path, text in sorted(texts.items()):
        # The same schema often exists once per database; one is enough for a picture.
        if not path.endswith(".sql") or is_test(path) or ("/sqlite/" in path and any("/postgresql/" in p for p in texts)):
            continue
        text = re.sub(r"--[^\n]*", "", text)
        for m in re.finditer(r"CREATE TABLE (?:IF NOT EXISTS )?\"?(?P<name>\w+)\"?\s*\(", text, re.I):
            columns = []
            for entry in _entries(text, m.end()):
                parts = entry.split()
                if foreign := re.match(r"(?:CONSTRAINT\s+\w+\s+)?FOREIGN KEY\s*\(\"?(\w+)\"?\)\s*REFERENCES\s+\"?(\w+)", entry, re.I):
                    edges.add(Edge(f"table:{m['name']}", f"table:{foreign[2]}", "foreign_key", foreign[1]))
                    for column in columns:
                        if column["name"] == foreign[1]:
                            column["key"] = "foreign"
                    continue
                if len(parts) < 2 or parts[0].upper() in ("CHECK", "UNIQUE", "PRIMARY", "CONSTRAINT", "EXCLUDE", "FOREIGN"):
                    continue
                name = parts[0].strip('"')
                reference = re.search(r"REFERENCES\s+\"?(\w+)", entry, re.I)
                columns.append({"name": name, "type": parts[1], "key": "primary" if "PRIMARY KEY" in entry.upper() else "foreign" if reference else None})
                if reference:
                    edges.add(Edge(f"table:{m['name']}", f"table:{reference[1]}", "foreign_key", name))
            nodes[m["name"]] = Node(f"table:{m['name']}", m["name"], "table", language="sql", detail={"columns": columns, "path": path})
        for m in re.finditer(r"ALTER TABLE \"?(\w+)\"? ADD (?:COLUMN )?(?:IF NOT EXISTS )?\"?(\w+)\"? (\w+)([^;]*)", text, re.I):
            if m[1] not in nodes or m[2].upper() == "CONSTRAINT" or any(c["name"] == m[2] for c in nodes[m[1]].detail["columns"]):
                continue
            reference = re.search(r"REFERENCES\s+\"?(\w+)", m[4], re.I)
            nodes[m[1]].detail["columns"].append({"name": m[2], "type": m[3], "key": "foreign" if reference else None})
            if reference:
                edges.add(Edge(f"table:{m[1]}", f"table:{reference[1]}", "foreign_key", m[2]))
    return list(nodes.values()), {e for e in edges if e.target.removeprefix("table:") in nodes}


def _entries(text: str, start: int) -> list[str]:
    """The comma-separated parts of a parenthesis that was opened just before `start`."""
    depth, quoted, entries, begin = 1, False, [], start
    for i in range(start, len(text)):
        c = text[i]
        if c == "'":
            quoted = not quoted
        elif quoted:
            continue
        elif c == "(":
            depth += 1
        elif c == ")":
            depth -= 1
        if depth == 0 or (c == "," and depth == 1):
            entries.append(text[begin:i].strip())
            begin = i + 1
        if depth == 0:
            break
    return [e for e in entries if e]


# --------------------------------------------------------------------------- output


def mermaid(graph: Graph, view: str = "components") -> str:
    """Mermaid text of one view: components, files, or database."""
    if view == "database":
        lines = ["erDiagram"]
        for node in graph.nodes:
            if node.kind == "table":
                lines.append(f"    {node.label} {{")
                lines += [f"        {re.sub(r'\W', '', c['type'])} {c['name']}{ {'primary': ' PK', 'foreign': ' FK'}.get(c['key'] or '', '')}" for c in node.detail["columns"]]
                lines.append("    }")
        lines += [f"    {e.target.split(':')[1]} ||--o{{ {e.source.split(':')[1]} : {e.label}" for e in graph.edges if e.kind == "foreign_key"]
        return "\n".join(lines)
    names: dict[str, str] = {}

    def name(node_id: str) -> str:
        return names.setdefault(node_id, f"n{len(names)}")

    lines = ["flowchart LR"]
    if view == "components":
        for node in graph.nodes:
            if node.kind == "component":
                lines.append(f'    {name(node.id)}["{node.label}<br/><small>{node.language}: {node.detail["role"]}</small>"]')
        lines += [f"    {name(e.source)} -->{f'|"{e.label}"|' if e.label else ''} {name(e.target)}" for e in graph.edges if e.kind == "depends"]
        return "\n".join(lines)
    files = [n for n in graph.nodes if n.kind == "file" and not n.detail["test"]]
    linked = {e.source for e in graph.edges if e.kind in ("imports", "references")} | {e.target for e in graph.edges if e.kind in ("imports", "references")}
    for component in (n for n in graph.nodes if n.kind == "component"):
        inside = [n for n in files if n.parent == component.id and n.id in linked]
        if inside:
            lines.append(f'    subgraph {name(component.id)}["{component.label}"]')
            lines += [f'        {name(n.id)}["{n.label}"]' for n in inside]
            lines.append("    end")
    shown = {n.id for n in files}
    lines += [f"    {name(e.source)} --> {name(e.target)}" for e in graph.edges if e.kind in ("imports", "references") and e.source in shown and e.target in shown]
    return "\n".join(lines)


def document(graph: Graph, title: str) -> str:
    """The generated `docs/diagrams.md`."""
    parts = [f"# {title}: diagrams", "", "Generated by GENII CODE from the source files. Regenerate it after changes instead of editing it.", "", "## Components", "", "```mermaid", mermaid(graph), "```"]
    if any(e.kind in ("imports", "references") for e in graph.edges):
        parts += ["", "## Files", "", "Tests are left out.", "", "```mermaid", mermaid(graph, "files"), "```"]
    if any(n.kind == "table" for n in graph.nodes):
        parts += ["", "## Database", "", "```mermaid", mermaid(graph, "database"), "```"]
    return "\n".join(parts) + "\n"


def hotspots(graph: Graph) -> dict:
    """Facts for an architecture review: large files, central files, import cycles, untested components."""
    files = [n for n in graph.nodes if n.kind == "file"]
    incoming: dict[str, int] = defaultdict(int)
    following: dict[str, set[str]] = defaultdict(set)
    for e in graph.edges:
        if e.kind == "imports":
            incoming[e.target] += 1
            following[e.source].add(e.target)
    tested = {n.parent for n in files if n.detail["test"]}
    return {
        "large_files": [{"path": n.id, "lines": n.detail["lines"]} for n in sorted(files, key=lambda n: -n.detail["lines"]) if n.detail["lines"] > 500][:20],
        "central_files": [{"path": p, "used_by": c} for p, c in sorted(incoming.items(), key=lambda kv: -kv[1])[:8] if c > 2],
        "cycles": _cycles(following),
        "components_without_tests": [n.label for n in graph.nodes if n.kind == "component" and n.id not in tested],
    }


def _cycles(following: dict[str, set[str]]) -> list[list[str]]:
    """Strongly connected groups of more than one file (Tarjan's algorithm, iterative)."""
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    on_stack: set[str] = set()
    groups = []
    for root in list(following):
        if root in index:
            continue
        work = [(root, iter(sorted(following[root])))]
        index[root] = low[root] = len(index)
        stack.append(root)
        on_stack.add(root)
        while work:
            node, children = work[-1]
            child = next(children, None)
            if child is None:
                work.pop()
                if work:
                    low[work[-1][0]] = min(low[work[-1][0]], low[node])
                if low[node] == index[node]:
                    group = []
                    while True:
                        member = stack.pop()
                        on_stack.discard(member)
                        group.append(member)
                        if member == node:
                            break
                    if len(group) > 1:
                        groups.append(sorted(group))
            elif child not in index:
                index[child] = low[child] = len(index)
                stack.append(child)
                on_stack.add(child)
                work.append((child, iter(sorted(following.get(child, ())))))
            elif child in on_stack:
                low[node] = min(low[node], index[child])
    return groups
