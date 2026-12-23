"""Generated programs run in isolation or not at all."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from genii_recursive.core.config import SandboxSettings
from genii_recursive.infrastructure.sandbox import Sandbox


@pytest.fixture
async def sandbox(sandbox_available):
    if not sandbox_available:
        pytest.skip("no sandbox on this machine")
    return Sandbox(SandboxSettings(timeout_seconds=2))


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
    home = Path.home()
    result = await sandbox.run(f"import os; print(dict(os.environ)); print(os.path.exists({str(home / '.ssh')!r}), os.listdir('/'))")
    assert "do not show" not in result.stdout
    assert "False" in result.stdout
    assert "'home'" not in result.stdout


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
    assert (await sandbox.run(code)).status == status


async def test_calls_are_made_apart_and_their_values_come_back(sandbox):
    report = await sandbox.call("seen = []\ndef f(x):\n    seen.append(x)\n    return seen", ["f(1)", "f('a')", "f()"])
    assert [r.value for r in report.results] == ["[1]", "['a']", None]
    assert "TypeError" in report.results[2].error


async def test_a_switched_off_sandbox_runs_nothing(tmp_path):
    marker = tmp_path / "ran"
    result = await Sandbox(SandboxSettings(backend="disabled")).run(f"open({str(marker)!r}, 'w')")
    assert result.status == "unavailable"
    assert not marker.exists()
