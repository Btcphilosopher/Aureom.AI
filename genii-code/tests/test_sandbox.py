"""Project code runs in here. These tests try to get out."""

import socket
import threading

import pytest

from genii_code.core.models import Phase
from genii_code.execution.sandbox import Limits, Sandbox

pytestmark = pytest.mark.toolchain()


@pytest.fixture
def box(tmp_path, settings):
    (tmp_path / "repo/.git").mkdir(parents=True)
    (tmp_path / "repo/.git/config").write_text("[core]\n")
    (tmp_path / "cache").mkdir()
    (tmp_path / "private.txt").write_text("not for builds")
    return Sandbox(tmp_path / "repo", tmp_path / "cache", settings)


def run(box, command, **kwargs):
    return box.run(["bash", "-c", command], phase=Phase.TEST, **kwargs)


def test_output_and_exit_code_are_real(box):
    record = run(box, "echo out; echo err >&2; exit 7")
    assert record.exit_code == 7 and not record.ok
    assert "out" in record.output and "err" in record.output
    assert record.isolation == "bubblewrap"


def test_the_project_is_writable_and_the_rest_is_not_there(box, tmp_path):
    assert run(box, "echo hello > made.txt").ok
    assert (tmp_path / "repo/made.txt").read_text() == "hello\n"
    assert not run(box, f"cat {tmp_path}/private.txt").ok
    assert not run(box, "ls /root /home/*").ok
    assert not run(box, "echo x >> .git/config").ok
    assert not run(box, "touch /usr/bin/x").ok


def test_the_environment_holds_no_secrets(box, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-never-be-seen")
    monkeypatch.setenv("SOME_TOKEN", "should-never-be-seen")
    assert "should-never-be-seen" not in run(box, "env; cat /proc/*/environ 2>/dev/null").output


def test_there_is_no_network_by_default(box):
    with socket.create_server(("127.0.0.1", 0)) as server:
        port = server.getsockname()[1]
        assert not run(box, f"exec 3<>/dev/tcp/127.0.0.1/{port}").ok
        assert run(box, f"exec 3<>/dev/tcp/127.0.0.1/{port}", network=True).ok


def test_other_processes_are_invisible(box):
    assert int(run(box, "ls -d /proc/[0-9]* | wc -l").output) < 10


def test_time_limit_ends_the_whole_process_tree(box):
    record = run(box, "sleep 60 & sleep 60", limits=Limits(wall_seconds=1))
    assert record.killed == "timeout" and record.seconds < 10 and not record.ok


def test_memory_limit(box):
    record = run(box, "python3 -c 'x = bytearray(900 << 20); import time; time.sleep(20)'", limits=Limits(memory_mb=200, wall_seconds=30))
    assert record.killed == "memory" and record.seconds < 15


def test_process_limit(box):
    record = run(box, "for i in $(seq 200); do sleep 20 & done; wait", limits=Limits(processes=40, wall_seconds=30))
    assert not record.ok and record.seconds < 15


def test_long_output_is_cut_and_marked(box):
    record = run(box, "head -c 5000000 /dev/zero | tr '\\0' x; echo; echo THE END", limits=Limits(output_kb=100))
    assert record.truncated and len(record.output) < 300_000


def test_cancelling(box):
    cancelled = threading.Event()
    threading.Timer(0.5, cancelled.set).start()
    record = run(box, "sleep 30", cancelled=cancelled)
    assert record.killed == "cancelled" and record.seconds < 10


def test_a_missing_program_is_reported(box):
    record = box.run(["no-such-program"], phase=Phase.TEST)
    assert not record.ok and record.output


def test_programs_cannot_redirect_what_the_host_writes(box, tmp_path):
    """Everything in the cache can be replaced by links. Logs and account files must not follow them."""
    victim = tmp_path / "victim"
    victim.mkdir()
    (victim / "hosts").write_text("precious")
    before = sorted(p.name for p in victim.iterdir())
    run(box, f"rm -rf /cache/* /cache/.[a-z]*; for d in logs etc home tmp state gradle; do ln -s {victim} /cache/$d; done")
    assert run(box, "cat /etc/hosts; echo log").output.count("localhost") == 2
    assert sorted(p.name for p in victim.iterdir()) == before and (victim / "hosts").read_text() == "precious"


def test_the_state_kept_by_the_host_is_out_of_reach(box):
    run(box, "echo hi")
    assert list((box.state / "logs").iterdir())
    assert not run(box, "ls /cache/../state /workspace/../state").ok


def test_a_mirror_script_is_not_written_through_a_link(tmp_path, settings):
    import dataclasses

    from genii_code.core.files import LinkInPath

    (tmp_path / "outside").mkdir()
    (tmp_path / "repo").mkdir()
    (tmp_path / "cache").mkdir()
    (tmp_path / "cache/gradle").symlink_to(tmp_path / "outside")
    with pytest.raises(LinkInPath):
        Sandbox(tmp_path / "repo", tmp_path / "cache", dataclasses.replace(settings, maven_mirror="https://example.org/"))
    assert not any((tmp_path / "outside").iterdir())
