"""Isolation for code a language model wrote.

The code sees a read-only Python installation, an empty /tmp and nothing else: no network, no home folder, no
environment variables, no capabilities, no new user namespaces. Memory, processor time, processes and output are
limited. When no isolation is available the code is not run, and the verifier reports that it could not decide.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import os
import secrets
import shutil
import signal
import sys
import tempfile
import time
from pathlib import Path
from typing import Literal

from pydantic import BaseModel

from ..core.config import SandboxSettings

# Runs inside the sandbox, before the program, as the first thing in it.
_LAUNCHER = """
import resource, runpy, sys
cpu, memory, processes, size = map(int, sys.argv[1:5])
for limit, value in ((resource.RLIMIT_CPU, cpu), (resource.RLIMIT_AS, memory), (resource.RLIMIT_NPROC, processes),
                     (resource.RLIMIT_FSIZE, size), (resource.RLIMIT_NOFILE, 64), (resource.RLIMIT_CORE, 0)):
    resource.setrlimit(limit, (value, value))
sys.argv = sys.argv[5:]
sys.path.insert(0, "/work")
runpy.run_path(sys.argv[0], run_name="__main__")
"""

# Calls functions of the program and reports what they return. It is never told what they should return: the
# comparison happens outside, so a program cannot pass by reading the expected values.
_HARNESS = """
import contextlib, copy, io, json, os, signal, sys
job = json.load(open("/work/job.json"))
out = os.fdopen(os.dup(1), "w")
os.dup2(os.open(os.devnull, os.O_WRONLY), 1)
def stop(*_): raise TimeoutError("the call did not finish")
signal.signal(signal.SIGALRM, stop)
def load():
    space = {"__name__": "candidate"}
    exec(compile(job["code"], "candidate.py", "exec"), space)
    return space
results = []
try:
    signal.setitimer(signal.ITIMER_REAL, job["seconds"])
    shared = load()
    signal.setitimer(signal.ITIMER_REAL, 0)
except BaseException as error:
    out.write(job["mark"] + json.dumps({"load_error": f"{type(error).__name__}: {error}"[:500]}) + "\\n"); out.flush(); os._exit(0)
for call in job["calls"]:
    try:
        signal.setitimer(signal.ITIMER_REAL, job["seconds"])
        with contextlib.redirect_stdout(io.StringIO()):
            value = eval(compile(call, "call", "eval"), shared if job["shared"] else load())
            if hasattr(value, "__next__"): value = list(value)
        results.append({"value": repr(value)[:4000]})
    except BaseException as error:
        results.append({"error": f"{type(error).__name__}: {error}"[:500]})
    finally:
        signal.setitimer(signal.ITIMER_REAL, 0)
out.write(job["mark"] + json.dumps({"results": results}) + "\\n"); out.flush(); os._exit(0)
"""

# hidden.json lists paths of this computer that must not be visible.
_PROBE = """
import json, os, socket
problems = []
try:
    socket.create_connection(("1.1.1.1", 53), 0.5); problems.append("network")
except OSError: pass
problems += [path for path in json.load(open("/work/hidden.json")) if os.path.exists(path)]
if os.access("/etc/shadow", os.R_OK): problems.append("/etc/shadow")
if os.getuid() == 0: problems.append("root")
try:
    open("/usr/genii_probe", "w"); problems.append("write")
except OSError: pass
if any(not k.startswith(("PATH", "PYTHON", "HOME", "LC_", "LANG", "PWD", "GPG", "OMP", "OPENBLAS", "HOSTNAME")) for k in os.environ): problems.append("environment")
print("isolated" if not problems else problems)
"""


class SandboxResult(BaseModel):
    status: Literal["ok", "error", "timeout", "output_limit", "resource_limit", "unavailable"]
    stdout: str = ""
    stderr: str = ""
    exit_code: int | None = None
    seconds: float = 0
    backend: str = "none"


class CallResult(BaseModel):
    call: str
    value: str | None = None
    error: str | None = None


class CallReport(BaseModel):
    """What each call returned. `problem` says why there are no results, `unavailable` that nothing was run."""

    results: list[CallResult] = []
    problem: str | None = None
    unavailable: bool = False


class Sandbox:
    def __init__(self, settings: SandboxSettings | None = None) -> None:
        self.settings = settings or SandboxSettings()
        self._backend: str | None = None
        self.reason = ""
        self._lock = asyncio.Lock()

    async def backend(self) -> str:
        """The isolation in use, after a check that it does isolate. 'none' if there is none."""
        async with self._lock:
            if self._backend is None:
                self._backend = await self._choose()
            return self._backend

    async def _choose(self) -> str:
        wanted = self.settings.backend
        if wanted == "disabled":
            self.reason = "the sandbox is switched off in the configuration"
            return "none"
        names = ["bubblewrap", "docker"] if wanted == "auto" else [wanted]
        reasons = []
        for name in names:
            if not shutil.which("bwrap" if name == "bubblewrap" else "docker"):
                reasons.append(f"{name} is not installed")
                continue
            # The first container start may have to fetch the image.
            with tempfile.NamedTemporaryFile(prefix="genii-probe-") as outside:
                files = {"main.py": _PROBE, "hidden.json": json.dumps([outside.name, *_hidden_paths(name)])}
                result = await self._execute(name, files, "main.py", "", 20 if name == "bubblewrap" else 120)
            if result.status == "ok" and result.stdout.strip() == "isolated":
                return name
            reasons.append(f"{name} does not isolate here: {(result.stdout or result.stderr).strip()[:200]}")
        self.reason = "; ".join(reasons)
        return "none"

    async def run(self, code: str, stdin: str = "", files: dict[str, str] | None = None) -> SandboxResult:
        """Run a program and return what it printed."""
        name = await self.backend()
        if name == "none":
            return SandboxResult(status="unavailable", stderr=self.reason)
        contents = {**(files or {}), "main.py": code}
        return await self._execute(name, contents, "main.py", stdin, self.settings.timeout_seconds)

    async def call(self, code: str, calls: list[str], shared: bool = False, seconds_per_call: float = 2) -> CallReport:
        """Load a program, evaluate each call against it and return the values as Python literals."""
        name = await self.backend()
        if name == "none":
            return CallReport(problem=self.reason, unavailable=True)
        mark = secrets.token_hex(8)
        job = {"code": code, "calls": calls, "shared": shared, "seconds": seconds_per_call, "mark": mark}
        files = {"main.py": _HARNESS, "job.json": json.dumps(job)}
        result = await self._execute(name, files, "main.py", "", self.settings.timeout_seconds)
        line = next((x for x in result.stdout.splitlines() if x.startswith(mark)), None)
        if line is None:
            detail = "the program did not finish in time" if result.status == "timeout" else "the program stopped itself"
            return CallReport(problem=f"{detail}. {result.stderr[-300:]}".strip())
        outcome = json.loads(line[len(mark) :])
        if "load_error" in outcome:
            return CallReport(problem=f"The program cannot be loaded. {outcome['load_error']}")
        pairs = zip(calls, outcome["results"], strict=False)
        return CallReport(results=[CallResult(call=c, **r) for c, r in pairs])

    # Backends

    def _command(self, name: str, folder: Path, entry: str, seconds: float, label: str, status_fd: int | None) -> list[str]:
        s = self.settings
        memory = s.memory_mb * 2**20
        limits = [str(max(1, int(seconds)) + 1), str(memory), str(s.max_processes), str(32 * 2**20)]
        program = ["-I", "/work/.launcher.py", *limits, f"/work/{entry}"]
        if name == "docker":
            return [
                "docker", "run", "--rm", "-i", "--name", label, "--network", "none", "--read-only", "--cap-drop", "ALL",
                "--security-opt", "no-new-privileges", "--memory", str(memory), "--memory-swap", str(memory),
                "--pids-limit", str(s.max_processes), "--cpus", "1", "--user", "65534:65534",
                "--tmpfs", "/tmp:size=64m,mode=1777", "--env", "HOME=/tmp",
                "--volume", f"{folder}:/work:ro", "--workdir", "/work", s.docker_image, "python", *program,
            ]  # fmt: skip
        command = [
            "bwrap", "--unshare-all", "--unshare-user", "--disable-userns", "--die-with-parent", "--new-session",
            "--cap-drop", "ALL", "--uid", "65534", "--gid", "65534", "--clearenv", "--setenv", "PATH", "/usr/bin",
            "--setenv", "HOME", "/tmp", "--setenv", "LANG", "C.UTF-8", "--setenv", "OMP_NUM_THREADS", "1",
            "--setenv", "OPENBLAS_NUM_THREADS", "1", "--json-status-fd", str(status_fd),
        ]  # fmt: skip
        # /tmp comes first: an installation below /tmp would otherwise be covered by it.
        command += ["--proc", "/proc", "--dev", "/dev", "--size", str(64 * 2**20), "--tmpfs", "/tmp"]
        for path in _runtime_paths():
            if path.is_symlink():
                command += ["--symlink", os.readlink(path), str(path)]
            else:
                command += ["--ro-bind", str(path), str(path)]
        command += ["--ro-bind", str(folder), "/work", "--chdir", "/work", "--", sys.executable, *program]
        return command

    async def _execute(self, name: str, files: dict[str, str], entry: str, stdin: str, seconds: float) -> SandboxResult:
        label = f"genii-sandbox-{secrets.token_hex(6)}"
        folder = Path(tempfile.mkdtemp(prefix="genii-sandbox-"))
        started = time.monotonic()
        reader, writer = os.pipe() if name == "bubblewrap" else (None, None)
        try:
            for relative, content in {**files, ".launcher.py": _LAUNCHER}.items():
                target = (folder / relative).resolve()
                if folder.resolve() not in target.parents:
                    raise ValueError(f"{relative} is outside the sandbox folder")
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_text(content, encoding="utf-8", errors="replace")
                target.chmod(0o644)
            folder.chmod(0o755)
            process = await asyncio.create_subprocess_exec(
                *self._command(name, folder, entry, seconds, label, writer),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
                pass_fds=[writer] if writer is not None else [],
                env=_client_environment(name),
            )
            watch = asyncio.create_task(self._watch(reader) if reader is not None else asyncio.Event().wait())
            try:
                status, out, err = await self._collect(process, stdin, seconds, label if name == "docker" else None, watch)
            finally:
                watch.cancel()
            code = process.returncode
            if status == "ok" and code:
                status = "error"
            return SandboxResult(
                status=status,  # type: ignore[arg-type]
                stdout=out.decode("utf-8", "replace"),
                stderr=err.decode("utf-8", "replace"),
                exit_code=code,
                seconds=time.monotonic() - started,
                backend=name,
            )
        finally:
            for descriptor in (reader, writer):
                if descriptor is not None:
                    os.close(descriptor)
            shutil.rmtree(folder, ignore_errors=True)

    async def _watch(self, status_fd: int) -> None:
        """Return when the sandbox holds too many processes or too much memory in total.

        The limits set inside count one process at a time, and the kernel does not apply the process limit to root.
        """
        os.set_blocking(status_fd, False)
        text = b""
        while b"}" not in text:
            with contextlib.suppress(BlockingIOError):
                text += os.read(status_fd, 4096)
            await asyncio.sleep(0.005)
        namespace = _namespace(json.loads(text.splitlines()[0])["child-pid"])
        while namespace:
            pids = [p for p in os.listdir("/proc") if p.isdigit() and _namespace(p) == namespace]
            # bubblewrap keeps one process of its own inside.
            if len(pids) > self.settings.max_processes + 1:
                return
            if sum(map(_resident_bytes, pids)) > self.settings.memory_mb * 2**20:
                return
            await asyncio.sleep(0.05)
        await asyncio.Event().wait()

    async def _collect(
        self, process: asyncio.subprocess.Process, stdin: str, seconds: float, container: str | None, watch: asyncio.Task
    ) -> tuple[str, bytes, bytes]:
        limit = self.settings.max_output_bytes
        assert process.stdin and process.stdout and process.stderr
        exceeded = asyncio.Event()

        async def read(stream: asyncio.StreamReader) -> bytes:
            kept = bytearray()
            # Reads to the end even when nothing more is kept: a pipe left full would never report the exit.
            while chunk := await stream.read(65536):
                kept.extend(chunk[: limit - len(kept)])
                if len(kept) >= limit:
                    exceeded.set()
            return bytes(kept)

        async def write(stream: asyncio.StreamWriter) -> None:
            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                stream.write(stdin.encode())
                await stream.drain()
            stream.close()

        out, err = asyncio.create_task(read(process.stdout)), asyncio.create_task(read(process.stderr))
        feed, ended = asyncio.create_task(write(process.stdin)), asyncio.create_task(process.wait())
        limited = asyncio.create_task(exceeded.wait())
        try:
            await asyncio.wait({ended, limited, watch}, timeout=seconds, return_when="FIRST_COMPLETED")
            if limited.done():
                status = "output_limit"
            elif watch.done() and not watch.exception():
                status = "resource_limit"
            else:
                status = "ok" if ended.done() else "timeout"
        finally:
            limited.cancel()
            await _stop(process, container)
        await asyncio.gather(ended, feed, return_exceptions=True)
        return status, await out, await err


def _namespace(pid: str | int) -> str | None:
    try:
        return os.readlink(f"/proc/{pid}/ns/pid")
    except OSError:
        return None


def _resident_bytes(pid: str) -> int:
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf("SC_PAGE_SIZE")
    except (OSError, IndexError, ValueError):
        return 0


async def _stop(process: asyncio.subprocess.Process, container: str | None) -> None:
    if process.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(process.pid, signal.SIGKILL)
        if container:
            # `rm` and not `kill`: it also removes a container that was created and has not started yet.
            remove = await asyncio.create_subprocess_exec(
                "docker",
                "rm",
                "--force",
                container,
                env=_client_environment("docker"),
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            await remove.wait()


def _hidden_paths(name: str) -> list[str]:
    """What a program must not see. A container has folders like /home of its own, so there it depends on their contents."""
    if name == "bubblewrap":
        return ["/root", "/home", "/etc/shadow", "/var"]
    home = Path.home()
    return ["/var/run/docker.sock", *(str(p) for p in home.iterdir() if home != Path("/"))]


def _client_environment(name: str) -> dict[str, str]:
    """For the program that starts the sandbox. Docker needs the user's settings to find its server; it does not pass
    them on to the container."""
    kept = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": "/tmp"}
    if name == "docker":
        kept |= {k: v for k, v in os.environ.items() if k in ("HOME", "XDG_RUNTIME_DIR") or k.startswith("DOCKER_")}
    return kept


def _runtime_paths() -> list[Path]:
    """What Python needs in order to start: the system libraries and the installation it belongs to."""
    paths = [Path("/usr"), *(Path(p) for p in ("/lib", "/lib64", "/bin") if Path(p).exists())]
    for prefix in dict.fromkeys((Path(sys.prefix), Path(sys.base_prefix), Path(sys.executable).resolve().parent.parent)):
        if not any(prefix == p or p in prefix.parents for p in paths):
            paths.append(prefix)
    return paths
