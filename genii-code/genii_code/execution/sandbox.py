"""Controlled execution of builds, tests and user commands.

Commands run inside bubblewrap: a private mount, PID, IPC and user namespace in which only the project
(`/workspace`) and its cache (`/cache`) are writable, the host's home directory and secrets are not
mounted at all, and the network does not exist unless the phase asks for it.

A watchdog enforces wall-clock, memory and process-count limits over the whole process tree, and every
run produces an ExecutionRecord holding what really happened. Nothing in GENII CODE reports a build or
test result that did not come from one of these records.
"""

from __future__ import annotations

import os
import resource
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import psutil

from genii_code.config import Settings
from genii_code.core.files import write_inside
from genii_code.core.models import ExecutionRecord, Phase

WORKSPACE = "/workspace"
CACHE = "/cache"

#: The only parts of /etc a toolchain needs. Everything else, including shadow and host keys, is absent.
_ETC = (
    "alternatives", "ld.so.cache", "ld.so.conf", "ld.so.conf.d", "nsswitch.conf", "localtime", "ssl",
    "ca-certificates", "fonts", "R", "java-21-openjdk", "java-17-openjdk", "mime.types", "protocols", "services",
)  # fmt: skip

#: Proxy and certificate settings, passed through only to phases that are allowed the network.
_NETWORK_ENV = (
    "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "http_proxy", "https_proxy", "no_proxy", "SSL_CERT_FILE",
    "REQUESTS_CA_BUNDLE", "PIP_CERT", "CURL_CA_BUNDLE", "NODE_EXTRA_CA_CERTS", "CARGO_HTTP_CAINFO",
    "GIT_SSL_CAINFO", "JAVA_TOOL_OPTIONS", "PIP_INDEX_URL", "UV_INDEX_URL", "GOPROXY", "npm_config_registry",
)  # fmt: skip

_TOOLS = (
    "python3", "python3.12", "python3.13", "uv", "cargo", "rustc", "gcc", "g++", "clang", "cmake", "ninja", "make",
    "java", "javac", "gradle", "mvn", "node", "npm", "tsc", "go", "Rscript", "R", "lua5.4", "ruby", "php",
    "iverilog", "verilator", "yosys", "sqlite3", "psql", "ruff", "rust-analyzer", "clangd", "gopls",
    "pyright-langserver", "typescript-language-server", "julia", "ghc", "zig", "swift", "dotnet", "kotlinc", "nasm",
)  # fmt: skip


class SandboxUnavailable(RuntimeError):
    """No isolation backend works here and unisolated execution was not explicitly allowed."""


@dataclass(frozen=True)
class Limits:
    wall_seconds: float = 600
    memory_mb: int = 6144
    processes: int = 512
    file_mb: int = 2048
    output_kb: int = 2048


LIMITS: dict[Phase, Limits] = {
    Phase.RESOLVE: Limits(wall_seconds=900),
    Phase.COMPILE: Limits(wall_seconds=900),
    Phase.TEST: Limits(wall_seconds=600),
    Phase.LINT: Limits(wall_seconds=120),
    Phase.BENCH: Limits(wall_seconds=300),
    Phase.VERIFY: Limits(wall_seconds=600),
    Phase.GENERATE: Limits(wall_seconds=300),
    Phase.PREVIEW: Limits(wall_seconds=300),
    Phase.PROBE: Limits(wall_seconds=300),
    Phase.RUN: Limits(wall_seconds=120),
}


@lru_cache(maxsize=1)
def bubblewrap() -> str | None:
    """Path to a bubblewrap that can really create namespaces on this host, else None."""
    path = shutil.which("bwrap")
    if not path:
        return None
    probe = [path, "--unshare-all", "--die-with-parent", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin",
             "--symlink", "usr/lib", "/lib", "--symlink", "usr/lib64", "/lib64", "--proc", "/proc", "--dev", "/dev",
             "/usr/bin/true"]  # fmt: skip
    try:
        return path if subprocess.run(probe, capture_output=True, timeout=15).returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def isolation_backend(settings: Settings) -> str:
    if bubblewrap():
        return "bubblewrap"
    return "process" if settings.allow_unisolated else "unavailable"


@lru_cache(maxsize=1)
def _host_roots() -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Read-only roots holding installed toolchains, and the PATH entries that lead to them."""
    roots: set[str] = set()
    path_entries: list[str] = []
    home = str(Path.home())
    for tool in _TOOLS:
        found = shutil.which(tool)
        if not found:
            continue
        directory = os.path.dirname(found)
        if directory not in path_entries:
            path_entries.append(directory)
        for location in {found, os.path.realpath(found)}:
            if location.startswith(("/usr/", "/bin/", "/sbin/", "/lib/")):
                continue
            parts = Path(location).parts
            if "uv" in parts and "tools" in parts:
                # A tool in its own environment (uv, pipx): the environment and the interpreter it was made with.
                environment = os.path.join(*parts[: parts.index("tools") + 2])
                roots.add(environment)
                interpreter = os.path.realpath(os.path.join(environment, "bin", "python"))
                if not interpreter.startswith(("/usr/", environment)):
                    roots.add(os.path.dirname(os.path.dirname(interpreter)))
            elif location.startswith(home + os.sep):
                # Only the executables themselves: ~/.cargo also holds registry credentials.
                roots.add(os.path.dirname(location) if ".cargo" in parts else location)
            elif parts[1] == "opt":
                roots.add(os.path.join("/", *parts[1:3]))
            else:
                roots.add(os.path.dirname(location))
    rustup = os.environ.get("RUSTUP_HOME") or os.path.join(home, ".rustup")
    if os.path.isdir(rustup):
        roots.add(rustup)
    return tuple(sorted(roots)), tuple(path_entries)


class Sandbox:
    """Runs commands against one project."""

    def __init__(self, repo: Path, cache: Path, settings: Settings) -> None:
        self.repo = repo.resolve()
        self.cache = cache.resolve()
        #: Written by GENII CODE only. Unlike the cache it cannot be changed from inside the sandbox.
        self.state = self.cache.parent / "state"
        self.settings = settings
        self.backend = isolation_backend(settings)
        for sub in ("home", "tmp"):
            (self.cache / sub).mkdir(parents=True, exist_ok=True)
        (self.state / "logs").mkdir(parents=True, exist_ok=True)
        if settings.maven_mirror:
            self._configure_maven_mirror(settings.maven_mirror)

    def _configure_maven_mirror(self, mirror: str) -> None:
        """Gradle reads this from its user home in every phase, so online and offline builds agree on repositories."""
        write_inside(
            self.cache, "gradle/init.d/genii-mirror.init.gradle.kts", f"""val mirror = "{mirror}"
val central = setOf("https://repo.maven.apache.org/maven2", "https://repo1.maven.org/maven2")
fun RepositoryHandler.useMirror() {{
    all {{ if (this is MavenArtifactRepository && url.toString().trimEnd('/') in central) setUrl(mirror) }}
}}
beforeSettings {{
    pluginManagement.repositories.useMirror()
    dependencyResolutionManagement.repositories.useMirror()
}}
"""
        )

    # ------------------------------------------------------------------ paths

    @property
    def root(self) -> str:
        """The project's path as commands see it."""
        return WORKSPACE if self.backend == "bubblewrap" else str(self.repo)

    @property
    def cache_root(self) -> str:
        return CACHE if self.backend == "bubblewrap" else str(self.cache)

    def relative(self, path: str) -> str | None:
        """Project-relative form of a path a tool printed, or None when it lies outside the project."""
        text = path.removeprefix("file://")
        if text.startswith("/"):
            root = self.root.rstrip("/") + "/"
            return os.path.normpath(text[len(root) :]) if text.startswith(root) else None
        cleaned = os.path.normpath(text)
        return None if cleaned.startswith("..") else cleaned

    # ------------------------------------------------------------------ environment

    def environment(self, *, network: bool, extra: dict[str, str] | None = None) -> dict[str, str]:
        cache = self.cache_root
        _, path_entries = _host_roots()
        path = [f"{cache}/venv/bin", *path_entries, "/usr/local/bin", "/usr/bin", "/bin"]
        env = {
            "PATH": os.pathsep.join(dict.fromkeys(path)),
            "HOME": f"{cache}/home",
            "TMPDIR": "/tmp" if self.backend == "bubblewrap" else f"{cache}/tmp",  # noqa: S108
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "TZ": "UTC",
            "TERM": "xterm-256color",
            "VIRTUAL_ENV": f"{cache}/venv",
            "PYTHONPYCACHEPREFIX": f"{cache}/pycache",
            "PYTHONUNBUFFERED": "1",
            "PIP_CACHE_DIR": f"{cache}/pip",
            "PIP_DISABLE_PIP_VERSION_CHECK": "1",
            "UV_CACHE_DIR": f"{cache}/uv",
            "UV_LINK_MODE": "copy",
            "CARGO_HOME": f"{cache}/cargo",
            "RUSTUP_HOME": os.environ.get("RUSTUP_HOME") or str(Path.home() / ".rustup"),
            "GRADLE_USER_HOME": f"{cache}/gradle",
            "npm_config_cache": f"{cache}/npm",
            "GOPATH": f"{cache}/go",
            "GOCACHE": f"{cache}/go-build",
            "GOFLAGS": "-mod=mod",
            "GOTOOLCHAIN": "local",
            "R_LIBS_USER": f"{cache}/r-library",
            "CMAKE_EXPORT_COMPILE_COMMANDS": "ON",
            "CI": "true",
            "GENII_SANDBOX": self.backend,
        }
        if network:
            env.update({k: os.environ[k] for k in _NETWORK_ENV if os.environ.get(k)})
        env.update(extra or {})
        return env

    def wrap(
        self, argv: list[str], *, cwd: str, network: bool, env: dict[str, str], read_only: bool = False
    ) -> list[str]:
        """Full argv that runs `argv` inside the sandbox."""
        bwrap = bubblewrap()
        assert bwrap is not None
        args = [bwrap, "--unshare-all", "--die-with-parent", "--clearenv", "--hostname", "genii",
                "--uid", "1000", "--gid", "1000"]  # fmt: skip
        if network:
            args.append("--share-net")
        args += ["--ro-bind", "/usr", "/usr", "--proc", "/proc", "--dev", "/dev", "--tmpfs", "/tmp", "--tmpfs", "/run"]  # noqa: S108 - inside the sandbox
        for name in ("bin", "sbin", "lib", "lib64", "lib32"):
            host = Path("/") / name
            if host.is_symlink():
                args += ["--symlink", os.readlink(host), str(host)]
            elif host.exists():
                args += ["--ro-bind", str(host), str(host)]
        for name in _ETC:
            args += ["--ro-bind-try", f"/etc/{name}", f"/etc/{name}"]
        identity = self._identity_files()
        for name, source in identity.items():
            args += ["--ro-bind", str(source), f"/etc/{name}"]
        roots, _ = _host_roots()
        for root in (*roots, *map(str, self.settings.extra_toolchain_roots)):
            args += ["--ro-bind-try", root, root]
        if network:
            args += ["--ro-bind-try", "/etc/resolv.conf", "/etc/resolv.conf"]
            for name in ("SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "PIP_CERT", "CARGO_HTTP_CAINFO"):
                bundle = os.environ.get(name)
                if bundle and os.path.isfile(bundle) and not bundle.startswith(("/etc/ssl", "/usr/")):
                    args += ["--ro-bind-try", bundle, bundle]
        args += ["--ro-bind" if read_only else "--bind", str(self.repo), WORKSPACE]
        # Repository metadata is GENII's record of what happened; a build must not be able to rewrite it.
        args += ["--ro-bind-try", str(self.repo / ".git"), f"{WORKSPACE}/.git"]
        args += ["--bind", str(self.cache), CACHE]
        for key, value in env.items():
            args += ["--setenv", key, value]
        args += ["--chdir", os.path.normpath(os.path.join(WORKSPACE, cwd)), "--", *argv]
        return args

    def _identity_files(self) -> dict[str, Path]:
        base = self.state / "etc"
        base.mkdir(exist_ok=True)
        content = {
            "passwd": f"root:x:0:0:root:/:/bin/sh\ngenii:x:1000:1000:GENII sandbox:{CACHE}/home:/bin/bash\n",
            "group": "root:x:0:\ngenii:x:1000:\n",
            "hosts": "127.0.0.1 localhost genii\n::1 localhost\n",
        }
        for name, text in content.items():
            target = base / name
            if not target.exists() or target.read_text() != text:
                target.write_text(text)
        return {name: base / name for name in content}

    # ------------------------------------------------------------------ execution

    def run(
        self,
        command: str | list[str],
        *,
        phase: Phase,
        component: str | None = None,
        cwd: str = ".",
        network: bool = False,
        env: dict[str, str] | None = None,
        limits: Limits | None = None,
        on_output: Callable[[str], None] | None = None,
        cancelled: threading.Event | None = None,
        read_only: bool = False,
    ) -> ExecutionRecord:
        """Run a command to completion and return what happened. Never raises for a failing command."""
        if self.backend == "unavailable":
            raise SandboxUnavailable(
                "bubblewrap is not usable on this host, so GENII CODE will not execute project code. "
                "Install bubblewrap (Debian/Ubuntu: apt install bubblewrap), or set GENII_ALLOW_UNISOLATED=1 "
                "to accept running with resource limits only."
            )
        limits = limits or LIMITS.get(phase, Limits())
        argv = ["/bin/bash", "-c", command] if isinstance(command, str) else list(command)
        shown = command if isinstance(command, str) else " ".join(command)
        record = ExecutionRecord(
            phase=phase, component=component, command=shown, cwd=cwd, network=network, isolation=self.backend
        )
        full_env = self.environment(network=network, extra=env)
        if self.backend == "bubblewrap":
            final, workdir, process_env = self.wrap(argv, cwd=cwd, network=network, env=full_env, read_only=read_only), None, {}
        else:
            final, workdir, process_env = argv, str(self.repo / cwd), full_env

        def set_limits() -> None:
            resource.setrlimit(resource.RLIMIT_FSIZE, (limits.file_mb << 20, limits.file_mb << 20))
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

        started = time.monotonic()
        try:
            process = subprocess.Popen(
                final, cwd=workdir, env=process_env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT, start_new_session=True, preexec_fn=set_limits,
            )  # fmt: skip
        except OSError as exc:
            record.exit_code, record.output = 127, f"{exc}\n"
            return record

        cap = limits.output_kb << 10
        chunks: list[bytes] = []
        size = 0

        def read() -> None:
            nonlocal size
            assert process.stdout is not None
            while data := os.read(process.stdout.fileno(), 65536):
                if on_output:
                    on_output(data.decode("utf-8", "replace"))
                if size < cap:
                    chunks.append(data[: cap - size])
                    record.truncated |= len(data) > cap - size
                else:
                    record.truncated = True
                size += len(data)

        reader = threading.Thread(target=read, daemon=True)
        reader.start()
        self._supervise(process, record, limits, started, cancelled)
        reader.join(timeout=5)
        record.exit_code = process.returncode
        record.seconds = round(time.monotonic() - started, 3)
        record.output = b"".join(chunks).decode("utf-8", "replace")
        log = self.state / "logs" / f"{record.id}.log"
        log.write_text(record.output)
        record.log_path = str(log)
        return record

    @staticmethod
    def _supervise(
        process: subprocess.Popen, record: ExecutionRecord, limits: Limits, started: float, cancelled: threading.Event | None
    ) -> None:
        root = psutil.Process(process.pid)
        interval = 0.02
        while True:
            try:
                process.wait(timeout=interval)
                return
            except subprocess.TimeoutExpired:
                interval = min(interval * 1.6, 0.25)
            reason = None
            if cancelled is not None and cancelled.is_set():
                reason = "cancelled"
            elif time.monotonic() - started > limits.wall_seconds:
                reason = "timeout"
            else:
                rss, count = 0, 0
                try:
                    for child in (root, *root.children(recursive=True)):
                        try:
                            rss += child.memory_info().rss
                            count += 1
                        except psutil.Error:
                            continue
                except psutil.Error:
                    pass
                megabytes = rss / (1 << 20)
                record.peak_memory_mb = round(max(record.peak_memory_mb, megabytes), 1)
                if megabytes > limits.memory_mb:
                    reason = "memory"
                elif count > limits.processes:
                    reason = "processes"
            if reason:
                record.killed = reason
                # Killing bubblewrap ends its PID namespace, and with it every descendant.
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
                process.wait()
                return


def tightened(phase: Phase, **changes) -> Limits:
    return replace(LIMITS.get(phase, Limits()), **changes)
