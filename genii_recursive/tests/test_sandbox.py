"""Generated programs run in isolation or not at all."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from functools import cache
from pathlib import Path

import pytest

from genii_recursive.core.config import SandboxSettings
from genii_recursive.infrastructure.sandbox import Sandbox


@cache
def usable(name: str) -> bool:
    """Whether the program itself works here. Asked without the sandbox, which could be wrong about it."""
    command = {
        "bubblewrap": ["bwrap", "--ro-bind", "/", "/", "true"],
        "docker": ["docker", "image", "inspect", SandboxSettings().docker_image],
    }
    return bool(shutil.which(command[name][0])) and subprocess.run(command[name], capture_output=True).returncode == 0


def containers() -> str:
    command = ["docker", "ps", "--all", "--format", "{{.Names}}"]
    return subprocess.run(command, capture_output=True, text=True, check=True).stdout


@pytest.fixture(params=["bubblewrap", "docker"])
async def sandbox(request):
    if not usable(request.param):
        pytest.skip(f"{request.param} does not work on this machine, or its image is missing")
    chosen = Sandbox(SandboxSettings(backend=request.param, timeout_seconds=3))
    assert await chosen.backend() == request.param, chosen.reason
    return chosen


async def test_a_program_runs_with_the_files_it_is_given(sandbox):
    result = await sandbox.run("print(open('data.csv').read().strip())", files={"data.csv": "a,b\n1,2\n"})
    assert (result.status, result.stdout.strip()) == ("ok", "a,b\n1,2")


@pytest.mark.parametrize(
    "code",
    [
        "import socket; socket.create_connection(('127.0.0.1', 8080), 1)",
        "import socket; socket.create_connection(('1.1.1.1', 53), 1)",
        "import urllib.request; urllib.request.urlopen('http://localhost', timeout=1)",
        "open('/etc/shadow').read()",
        "open('/usr/evil', 'w')",
        "import os; os.setuid(0)",
        "import os; os.unshare(os.CLONE_NEWUSER)",
    ],
)
async def test_nothing_outside_can_be_reached(sandbox, code):
    result = await sandbox.run(f"{code}\nprint('escaped')")
    assert result.status == "error"
    assert "escaped" not in result.stdout


async def test_it_sees_neither_the_environment_nor_the_home_folder(sandbox, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "do not show")
    monkeypatch.setenv("DOCKER_SECRET", "do not show")
    mine = [str(p) for p in Path.home().iterdir()]
    assert mine
    result = await sandbox.run(f"import os; print(dict(os.environ)); print([p for p in {mine!r} if os.path.exists(p)])")
    assert "do not show" not in result.stdout
    assert result.stdout.splitlines()[-1] == "[]"


async def test_a_sandbox_that_shows_files_of_this_computer_is_not_used(sandbox, monkeypatch):
    monkeypatch.setattr("genii_recursive.infrastructure.sandbox._hidden_paths", lambda _: ["/work"])
    leaky = Sandbox(sandbox.settings)
    assert await leaky.backend() == "none"
    assert (await leaky.run("print(1)")).status == "unavailable"


async def test_it_cannot_signal_processes_outside(sandbox):
    result = await sandbox.run(f"import os\ntry:\n  os.kill({os.getpid()}, 0); print('seen')\nexcept OSError: print('hidden')")
    assert result.stdout.strip() == "hidden"


@pytest.mark.parametrize(
    ("code", "status"),
    [
        ("while True: pass", "timeout"),
        ("import time; time.sleep(60)", "timeout"),
        ("x = 'a' * 10**10", "error"),
        ("while True: print('x' * 1000)", "output_limit"),
        ("import os\nwhile True: os.fork()", "resource_limit"),
    ],
)
async def test_a_program_cannot_use_up_the_machine(sandbox, code, status):
    result = await sandbox.run(code)
    if sandbox.settings.backend == "docker" and status == "resource_limit":
        # Docker refuses the next process, and that ends the program from within.
        assert result.status == "error" and "BlockingIOError" in result.stderr or result.status == "timeout"
    else:
        assert result.status == status


async def test_calls_are_made_apart_and_their_values_come_back(sandbox):
    report = await sandbox.call("seen = []\ndef f(x):\n    seen.append(x)\n    return seen", ["f(1)", "f('a')", "f()"])
    assert [r.value for r in report.results] == ["[1]", "['a']", None]
    assert "TypeError" in report.results[2].error


async def test_a_switched_off_sandbox_runs_nothing(tmp_path):
    marker = tmp_path / "ran"
    result = await Sandbox(SandboxSettings(backend="disabled")).run(f"open({str(marker)!r}, 'w')")
    assert result.status == "unavailable"
    assert not marker.exists()


async def test_nothing_is_left_behind(sandbox, tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    assert (await sandbox.run("while True: pass")).status == "timeout"
    assert not list(tmp_path.iterdir())
    if sandbox.settings.backend == "docker":
        assert "genii-sandbox-" not in containers()
