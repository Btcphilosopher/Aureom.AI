"""An interactive shell inside the project's sandbox."""

from __future__ import annotations

import contextlib
import fcntl
import os
import pty
import resource
import signal
import struct
import subprocess
import termios
import threading
import time
from collections.abc import Callable

import psutil

from genii_code.execution.sandbox import SandboxUnavailable
from genii_code.project.project import Project

MEMORY_MB, PROCESSES, IDLE_SECONDS = 6144, 256, 3600


class Terminal:
    """The shell sees what builds see: the project, its caches and tools, read-only system files, and no secrets."""

    def __init__(self, project: Project, on_output: Callable[[bytes], None], on_exit: Callable[[str], None], *, network: bool = False, columns: int = 100, rows: int = 30) -> None:
        sandbox = project.sandbox
        if sandbox.backend == "unavailable":
            raise SandboxUnavailable("The terminal needs bubblewrap, which is not usable on this machine.")
        env = sandbox.environment(network=network, extra={"PS1": r"\[\e[36m\]\w\[\e[0m\] $ ", "HISTFILE": "/dev/null"})
        env.pop("CI", None)
        shell = ["/bin/bash", "--norc", "--noprofile", "-i"]
        if sandbox.backend == "bubblewrap":
            argv, cwd, process_env = sandbox.wrap(shell, cwd=".", network=network, env=env), None, {}
        else:
            argv, cwd, process_env = shell, str(project.repo), env
        self._on_output, self._on_exit = on_output, on_exit
        master, slave = pty.openpty()
        self._master = master
        self.resize(columns, rows)

        def prepare() -> None:
            os.setsid()
            fcntl.ioctl(slave, termios.TIOCSCTTY, 0)
            resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
            resource.setrlimit(resource.RLIMIT_FSIZE, (2048 << 20, 2048 << 20))

        self.process = subprocess.Popen(argv, cwd=cwd, env=process_env, stdin=slave, stdout=slave, stderr=slave, preexec_fn=prepare, close_fds=True)
        os.close(slave)
        self._used = time.monotonic()
        self._reason = ""
        threading.Thread(target=self._read, daemon=True, name="terminal").start()
        threading.Thread(target=self._watch, daemon=True, name="terminal-limits").start()

    def write(self, data: bytes) -> None:
        self._used = time.monotonic()
        with contextlib.suppress(OSError):
            os.write(self._master, data)

    def resize(self, columns: int, rows: int) -> None:
        columns, rows = min(max(columns, 2), 1000), min(max(rows, 2), 500)
        with contextlib.suppress(OSError):
            fcntl.ioctl(self._master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, columns, 0, 0))

    def close(self, reason: str = "") -> None:
        self._reason = self._reason or reason
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(self.process.pid, signal.SIGKILL)

    def _read(self) -> None:
        while True:
            try:
                data = os.read(self._master, 65536)
            except OSError:
                break
            if not data:
                break
            self._used = time.monotonic()
            self._on_output(data)
        self.process.wait()
        with contextlib.suppress(OSError):
            os.close(self._master)
        self._on_exit(self._reason or f"The shell ended with {self.process.returncode}.")

    def _watch(self) -> None:
        """The same kind of limits a build has: memory, processes, and time without activity."""
        while self.process.poll() is None:
            time.sleep(1)
            memory = count = 0
            with contextlib.suppress(psutil.Error):
                for child in psutil.Process(self.process.pid).children(recursive=True):
                    with contextlib.suppress(psutil.Error):
                        memory += child.memory_info().rss
                        count += 1
            if memory >> 20 > MEMORY_MB:
                self.close(f"Stopped: more than {MEMORY_MB} MB of memory in use.")
            elif count > PROCESSES:
                self.close(f"Stopped: more than {PROCESSES} processes.")
            elif time.monotonic() - self._used > IDLE_SECONDS:
                self.close("Stopped after an hour without activity.")
