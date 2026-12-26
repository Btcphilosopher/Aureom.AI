"""Language intelligence from real language servers, over the Language Server Protocol.

Servers read the project's own build files and may load its plugins, so they run in the same sandbox as
builds: the project is mounted read-only and there is no network. The server sees the editor's unsaved
text, so answers fit what is on the screen.
"""

from __future__ import annotations

import contextlib
import itertools
import json
import os
import shutil
import signal
import subprocess
import threading
import time
from functools import lru_cache
from typing import Any
from urllib.parse import quote, unquote

from genii_code.execution.sandbox import Sandbox
from genii_code.execution.toolchains import for_path
from genii_code.project.project import Project


class LspError(RuntimeError):
    pass


#: language -> (program, arguments). Only servers that are installed are used.
SERVERS: dict[str, tuple[str, ...]] = {
    "python": ("pyright-langserver", "--stdio"),
    "rust": ("rust-analyzer",),
    "c": ("clangd", "--background-index=false", "--log=error"),
    "cpp": ("clangd", "--background-index=false", "--log=error"),
    "typescript": ("typescript-language-server", "--stdio"),
    "javascript": ("typescript-language-server", "--stdio"),
    "go": ("gopls",),
}
TIMEOUT = 20.0


@lru_cache
def _usable(program: str) -> bool:
    """rustup installs a `rust-analyzer` that only explains how to get the real one, so being found is not enough."""
    if not shutil.which(program):
        return False
    if program != "rust-analyzer":
        return True
    return subprocess.run([program, "--version"], capture_output=True, timeout=15).returncode == 0


def server_for(path: str) -> tuple[str, ...] | None:
    toolchain = for_path(path)
    command = SERVERS.get(toolchain.id) if toolchain else None
    return command if command and _usable(command[0]) else None


class LanguageServer:
    def __init__(self, sandbox: Sandbox, command: tuple[str, ...], workdir: str) -> None:
        self.sandbox, self.command = sandbox, command
        self.root = f"{sandbox.root}/{workdir}".rstrip("/.") if workdir != "." else sandbox.root
        env = sandbox.environment(network=False)
        if sandbox.backend == "bubblewrap":
            argv, cwd, process_env = sandbox.wrap(list(command), cwd=workdir, network=False, env=env, read_only=True), None, {}
        else:
            argv, cwd, process_env = list(command), str(sandbox.repo / workdir), env
        self.process = subprocess.Popen(argv, cwd=cwd, env=process_env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, start_new_session=True)
        self._ids = itertools.count(1)
        self._pending: dict[int, tuple[threading.Event, dict]] = {}
        self._write_lock, self._lock = threading.Lock(), threading.Lock()
        self.documents: dict[str, tuple[int, str]] = {}
        self.diagnostics: dict[str, list[dict]] = {}
        self._diagnosed = threading.Condition()
        self.used = time.monotonic()
        threading.Thread(target=self._read, daemon=True, name=f"lsp-{command[0]}").start()
        result = self.request("initialize", {
            "processId": None, "rootUri": self.uri_of_root(), "workspaceFolders": [{"uri": self.uri_of_root(), "name": "project"}],
            "capabilities": {
                "textDocument": {
                    "synchronization": {}, "publishDiagnostics": {}, "hover": {"contentFormat": ["markdown", "plaintext"]}, "definition": {"linkSupport": False}, "references": {},
                    "completion": {"completionItem": {"snippetSupport": False, "documentationFormat": ["markdown", "plaintext"]}}, "rename": {}, "signatureHelp": {},
                },
                "workspace": {"workspaceFolders": True, "configuration": True, "workspaceEdit": {"documentChanges": False}},
            },
        }, timeout=40)  # fmt: skip
        self.capabilities = result.get("capabilities", {})
        self.notify("initialized", {})

    # ------------------------------------------------------------------ paths

    def uri_of_root(self) -> str:
        return "file://" + quote(self.root)

    def uri(self, path: str) -> str:
        return "file://" + quote(f"{self.sandbox.root}/{path}")

    def path(self, uri: str) -> str | None:
        """Project path of a location, or None when it lies in a library."""
        return self.sandbox.relative(unquote(uri.removeprefix("file://"))) if uri.startswith("file://") else None

    # ------------------------------------------------------------------ protocol

    def _send(self, message: dict) -> None:
        body = json.dumps({"jsonrpc": "2.0", **message}).encode()
        assert self.process.stdin is not None
        with self._write_lock:
            try:
                self.process.stdin.write(f"Content-Length: {len(body)}\r\n\r\n".encode() + body)
                self.process.stdin.flush()
            except (OSError, ValueError) as exc:
                raise LspError(f"{self.command[0]} has stopped.") from exc

    def notify(self, method: str, params: dict) -> None:
        self._send({"method": method, "params": params})

    def request(self, method: str, params: dict, timeout: float = TIMEOUT) -> Any:
        number = next(self._ids)
        done, box = threading.Event(), {}
        self._pending[number] = (done, box)
        try:
            self._send({"id": number, "method": method, "params": params})
            if not done.wait(timeout):
                with contextlib.suppress(LspError):
                    self.notify("$/cancelRequest", {"id": number})
                raise LspError(f"{self.command[0]} did not answer within {timeout:.0f} seconds.")
        finally:
            self._pending.pop(number, None)
        if "error" in box:
            raise LspError(box["error"].get("message", "The language server reported an error."))
        return box.get("result")

    def _read(self) -> None:
        stream = self.process.stdout
        assert stream is not None
        while True:
            length = 0
            while (line := stream.readline()) not in (b"", b"\r\n"):
                if line.lower().startswith(b"content-length:"):
                    length = int(line.split(b":")[1])
            if not length or length > 50_000_000:
                break
            try:
                message = json.loads(stream.read(length))
            except json.JSONDecodeError:
                continue
            self._receive(message)
        for done, box in list(self._pending.values()):
            box["error"] = {"message": f"{self.command[0]} has stopped."}
            done.set()

    def _receive(self, message: dict) -> None:
        if "method" in message and "id" in message:
            # Servers ask for settings; answering "nothing special" lets them use their defaults.
            count = len(message.get("params", {}).get("items", [])) if message["method"] == "workspace/configuration" else 0
            with contextlib.suppress(LspError):
                self._send({"id": message["id"], "result": [None] * count if count else None})
        elif message.get("method") == "textDocument/publishDiagnostics":
            with self._diagnosed:
                self.diagnostics[message["params"]["uri"]] = message["params"]["diagnostics"]
                self._diagnosed.notify_all()
        elif "id" in message and message["id"] in self._pending:
            done, box = self._pending[message["id"]]
            box.update(message)
            done.set()

    # ------------------------------------------------------------------ documents

    def sync(self, path: str, text: str) -> None:
        """Tell the server what the document looks like now."""
        self.used = time.monotonic()
        uri = self.uri(path)
        with self._lock:
            known = self.documents.get(path)
            if known is None:
                toolchain = for_path(path)
                self.documents[path] = (1, text)
                self.diagnostics.pop(uri, None)
                self.notify("textDocument/didOpen", {"textDocument": {"uri": uri, "languageId": toolchain.id if toolchain else "plaintext", "version": 1, "text": text}})
            elif known[1] != text:
                version = known[0] + 1
                self.documents[path] = (version, text)
                self.diagnostics.pop(uri, None)
                self.notify("textDocument/didChange", {"textDocument": {"uri": uri, "version": version}, "contentChanges": [{"text": text}]})

    def wait_diagnostics(self, path: str, timeout: float) -> list[dict] | None:
        uri = self.uri(path)
        with self._diagnosed:
            self._diagnosed.wait_for(lambda: uri in self.diagnostics, timeout)
            return self.diagnostics.get(uri)

    @property
    def alive(self) -> bool:
        return self.process.poll() is None

    def stop(self) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.process.pid, signal.SIGKILL)
        self.process.wait()


class LanguageServers:
    """One server per project and language, started when first needed and stopped when idle."""

    IDLE = 900

    def __init__(self) -> None:
        self._servers: dict[tuple[str, str, str], LanguageServer] = {}
        self._lock = threading.Lock()

    def get(self, project: Project, path: str) -> LanguageServer:
        command = server_for(path)
        if command is None:
            raise LspError("No language server is installed for this file type.")
        component = project.component_of(path)
        workdir = component.path if component else "."
        key = (project.slug, command[0], workdir)
        with self._lock:
            for other, server in list(self._servers.items()):
                if not server.alive or (other != key and time.monotonic() - server.used > self.IDLE):
                    server.stop()
                    del self._servers[other]
            if key not in self._servers:
                self._servers[key] = LanguageServer(project.sandbox, command, workdir)
            return self._servers[key]

    def stop(self, slug: str | None = None) -> None:
        with self._lock:
            for key, server in list(self._servers.items()):
                if slug is None or key[0] == slug:
                    server.stop()
                    del self._servers[key]

    # ------------------------------------------------------------------ queries

    def query(self, project: Project, method: str, path: str, text: str, line: int = 1, column: int = 1, new_name: str = "") -> Any:
        """Editor positions are 1-based, as shown to people."""
        project.workspace.resolve(path)
        server = self.get(project, path)
        server.sync(path, text)
        where = {"textDocument": {"uri": server.uri(path)}, "position": {"line": line - 1, "character": column - 1}}
        if method == "diagnostics":
            found = server.wait_diagnostics(path, 12)
            return None if found is None else [_diagnostic(d) for d in found]
        if method == "definition":
            return _locations(server, project, server.request("textDocument/definition", where))
        if method == "references":
            return _locations(server, project, server.request("textDocument/references", {**where, "context": {"includeDeclaration": True}}))
        if method == "hover":
            result = server.request("textDocument/hover", where)
            return {"text": _markup(result["contents"])} if result else None
        if method == "completion":
            result = server.request("textDocument/completion", where)
            items = result.get("items", []) if isinstance(result, dict) else result or []
            return [{"label": i["label"], "kind": i.get("kind", 1), "detail": i.get("detail", ""), "insert": i.get("insertText") or i["label"], "sort": i.get("sortText", i["label"])} for i in items[:300]]
        if method == "rename":
            result = server.request("textDocument/rename", {**where, "newName": new_name}) or {}
            edits: dict[str, list[dict]] = {}
            for uri, changes in (result.get("changes") or {c["textDocument"]["uri"]: c["edits"] for c in result.get("documentChanges", [])}).items():
                target = server.path(uri)
                if target is None:
                    raise LspError("The name is defined outside the project and cannot be changed here.")
                edits[target] = [{**_range(e["range"]), "text": e["newText"]} for e in changes]
            return edits
        raise LspError(f"Unknown request: {method}")


def _range(value: dict) -> dict:
    return {"line": value["start"]["line"] + 1, "column": value["start"]["character"] + 1, "end_line": value["end"]["line"] + 1, "end_column": value["end"]["character"] + 1}


def _diagnostic(item: dict) -> dict:
    return {**_range(item["range"]), "severity": {1: "error", 2: "warning"}.get(item.get("severity", 1), "info"), "message": item["message"], "source": item.get("source", "")}


def _locations(server: LanguageServer, project: Project, result: Any) -> list[dict]:
    found = []
    for item in [result] if isinstance(result, dict) else result or []:
        uri, span = item.get("uri") or item["targetUri"], item.get("range") or item["targetSelectionRange"]
        path = server.path(uri)
        entry = {"path": path, "external": unquote(uri.removeprefix("file://")).rsplit("/", 1)[-1] if path is None else None, **_range(span), "text": ""}
        if path and project.workspace.exists(path):
            lines = project.workspace.read(path).splitlines()
            entry["text"] = lines[span["start"]["line"]].strip()[:200] if span["start"]["line"] < len(lines) else ""
        found.append(entry)
    return found


def _markup(contents: Any) -> str:
    if isinstance(contents, list):
        return "\n\n".join(_markup(c) for c in contents)
    if isinstance(contents, dict):
        return f"```{contents['language']}\n{contents['value']}\n```" if "language" in contents else contents.get("value", "")
    return str(contents)



