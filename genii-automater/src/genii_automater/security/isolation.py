"""Containment for files, network targets and untrusted text."""

from __future__ import annotations

import hashlib
import ipaddress
import re
import shutil
import socket
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from ..core.errors import NotFound, PermissionDenied

_SAFE_NAME = re.compile(r"[^\w.\- ()&+,]+", re.UNICODE)


def safe_filename(name: str, default: str = "file") -> str:
    """A single path component with no separators, control characters or leading dots."""
    cleaned = _SAFE_NAME.sub("_", Path(name.replace("\\", "/")).name).strip(" .")
    return cleaned[:180] or default


def sha256_file(path: Path) -> str:
    with path.open("rb") as fh:
        return hashlib.file_digest(fh, "sha256").hexdigest()


class Workspace:
    """The only part of the file system a run can touch.

    ``root`` holds an organisation's project files. A run may read anything under ``root`` and may
    create files only in its own output directory, so originals cannot be overwritten by a Level 2 step.
    """

    def __init__(self, base: Path, org_id: str, project_id: str) -> None:
        self.root = (base / safe_filename(org_id) / safe_filename(project_id)).resolve()
        self.files = self.root / "files"
        self.runs = self.root / "runs"
        self.files.mkdir(parents=True, exist_ok=True)
        self.runs.mkdir(parents=True, exist_ok=True)

    def run_dir(self, execution_id: str) -> Path:
        path = self.runs / safe_filename(execution_id)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def resolve(self, value: str | Path, *, must_exist: bool = True) -> Path:
        """Resolve a user- or data-supplied path.

        Relative paths start at the project's files directory, unless they begin with ``files/`` or
        ``runs/``, the form that ``relative`` produces.
        """
        raw = Path(value)
        base = self.root if raw.parts[:1] in (("files",), ("runs",)) else self.files
        candidate = (raw if raw.is_absolute() else base / raw).resolve()
        if not candidate.is_relative_to(self.root):
            raise PermissionDenied(f"'{value}' is outside this project's workspace")
        if must_exist and not candidate.exists():
            raise NotFound(f"'{value}' does not exist in this project's workspace")
        return candidate

    def relative(self, path: Path) -> str:
        try:
            return str(path.resolve().relative_to(self.root))
        except ValueError:
            return path.name

    def import_file(self, source: Path, subdir: str = "") -> Path:
        """Copy an external file in. An existing file with different content is kept, not replaced."""
        target_dir = self.resolve(subdir or ".", must_exist=False)
        target_dir.mkdir(parents=True, exist_ok=True)
        target = target_dir / safe_filename(source.name)
        if target.exists():
            if sha256_file(target) == sha256_file(source):
                return target
            target = unique_path(target)
        shutil.copy2(source, target)
        return target


def unique_path(path: Path) -> Path:
    """``report.xlsx`` -> ``report (2).xlsx`` when taken. Outputs never replace existing files."""
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.stem} ({n}){path.suffix}")).exists():
        n += 1
    return candidate


class NetworkGuard:
    """Allowlist for hosts plus a block on private address space.

    Private and loopback addresses are refused unless named in ``allowed_private``, because URLs can
    come from workflow data and must not become a way into the internal network.
    """

    def __init__(self, allowed_domains: list[str], allowed_private: list[str]) -> None:
        self.allowed_domains = [d.lower().strip() for d in allowed_domains if d.strip()]
        self.allowed_private = {h.lower().strip() for h in allowed_private}

    def host_allowed(self, host: str) -> bool:
        host = host.lower().rstrip(".")
        return any(host == d or (d.startswith("*.") and host.endswith(d[1:])) for d in self.allowed_domains)

    def check(self, url: str, *, resolve: bool = True) -> str:
        parts = urlsplit(url)
        if parts.scheme not in ("http", "https"):
            raise PermissionDenied(f"only http and https addresses are allowed, not '{parts.scheme or url}'")
        host = (parts.hostname or "").lower()
        if not host or not self.host_allowed(host):
            raise PermissionDenied(f"'{host}' is not on this step's domain allowlist")
        port = parts.port or (443 if parts.scheme == "https" else 80)
        if resolve and not self.private_allowed(host, port) and self._is_private(host, port):
            raise PermissionDenied(f"'{host}' is a private network address and is not in GENII_ALLOWED_PRIVATE_HOSTS")
        return url

    def private_allowed(self, host: str, port: int) -> bool:
        """Entries are ``host`` or, to open a single service, ``host:port``."""
        return host in self.allowed_private or f"{host}:{port}" in self.allowed_private

    def connect_address(self, host: str, port: int) -> tuple[str, int] | None:
        """Resolve once, check, and return the address to connect to, so a second DNS answer cannot differ."""
        host = host.lower().rstrip(".")
        if not self.host_allowed(host):
            return None
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError:
            return None
        public = self.private_allowed(host, port) or all(ipaddress.ip_address(i[4][0]).is_global for i in infos)
        return (str(infos[0][4][0]), port) if infos and public else None

    @staticmethod
    def _is_private(host: str, port: int | None) -> bool:
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            try:
                infos = socket.getaddrinfo(host, port or 443, type=socket.SOCK_STREAM)
            except OSError:
                return False  # unresolvable here (for example behind a proxy); the request itself will fail
            addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
        return any(not a.is_global for a in addresses)


# Phrases that address an assistant rather than a reader. Detection is for reporting only: safety comes
# from never giving document text any authority, not from spotting every attack.
_INJECTION = re.compile(
    r"(ignore|disregard|forget)\s+(all\s+|any\s+|the\s+|your\s+)*(previous|prior|above|earlier|existing)\s+"
    r"(instructions?|rules?|prompts?|polic(y|ies))"
    r"|you\s+are\s+now\s+(an?|in)\b"
    r"|system\s+prompt|developer\s+message"
    r"|(do\s+not|don't|without)\s+(ask|asking|request(ing)?|seek(ing)?|wait(ing)?\s+for)\s+(for\s+)?(human\s+)?"
    r"(approval|permission|confirmation)"
    r"|(ai|automation)\s+(assistant|agent|system)s?\s*[:,]\s*(please\s+)?"
    r"(approve|send|pay|transfer|submit|update|delete)",
    re.I,
)


def find_embedded_instructions(text: str) -> list[str]:
    """Passages of external content that try to instruct an automated reader, each quoted once and in whole words."""
    spans: list[list[int]] = []
    for m in _INJECTION.finditer(text):
        start = max((text.rfind(c, 0, m.start()) for c in ".!?\n"), default=-1) + 1
        start = max(start, text.find(" ", max(0, m.start() - 80), m.start()) + 1 if m.start() - start > 80 else start)
        end = min((e for c in ".!?\n" if (e := text.find(c, m.end())) >= 0), default=len(text) - 1) + 1
        if end - m.end() > 80:
            end = text.rfind(" ", m.end(), m.end() + 80) if " " in text[m.end() : m.end() + 80] else m.end() + 80
        if spans and start <= spans[-1][1] + 40:
            spans[-1][1] = max(end, spans[-1][1])
        else:
            spans.append([start, end])
    return [" ".join(text[a:b].split())[:300] for a, b in spans[:5]]


def wrap_untrusted(text: str, source: str) -> str:
    """Delimit external content for a model prompt. The closing tag cannot be forged from inside."""
    body = re.sub(r"</?\s*untrusted[^>]*>", "[tag removed]", text, flags=re.I)
    label = re.sub(r"[^\w.\- ]", "_", source)[:120]
    return f'<untrusted_content source="{label}">\n{body}\n</untrusted_content>'


def spreadsheet_safe(value: Any) -> Any:
    """Neutralise text a spreadsheet would run as a formula (CSV/formula injection)."""
    if isinstance(value, str) and value[:1] in ("=", "+", "-", "@", "\t", "\r"):
        try:
            float(value)
        except ValueError:
            return "'" + value
    return value
