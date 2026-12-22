"""Desktop automation in an isolated virtual display."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

import pytest

from genii_automater.config import Settings
from genii_automater.core.errors import GeniiError, PermissionDenied, TransientError
from genii_automater.desktop.controller import X11Backend, create_backend
from genii_automater.desktop.interaction import DesktopAction as A
from genii_automater.desktop.interaction import DesktopSession

pytestmark = pytest.mark.desktop


@pytest.fixture()
def desktop(tmp_path: Path) -> Iterator[DesktopSession]:
    # A terminal is not among the default applications. Here it stands in for a small program to control.
    settings = Settings(home=tmp_path / "home", _env_file=None, desktop_allowed_apps=["xterm", "soffice"])  # type: ignore[call-arg]
    with DesktopSession(create_backend(settings), tmp_path / "run", tmp_path) as session:
        yield session


def test_launch_type_clipboard_and_windows(desktop: DesktopSession, tmp_path: Path) -> None:
    result = desktop.run([
        A(kind="launch", app="xterm", args=["-T", "Notes", "-fa", "Monospace", "-fs", "14"], window="Notes"),
        A(kind="type", text="echo Quarterly figures > out.txt; cat out.txt\n"),
        A(kind="verify_text", text="Quarterly figures"),
        A(kind="launch", app="xterm", args=["-T", "Second"], window="Second"),
        A(kind="switch_window", window="Notes"),
        A(kind="set_clipboard", text="copied £42"),
    ])  # fmt: skip
    assert (tmp_path / "out.txt").read_text() == "Quarterly figures\n"
    assert {"Notes", "Second"} <= set(result["windows"]) and desktop.backend.get_clipboard() == "copied £42"
    assert next(w for w in desktop.backend.windows() if w.active).title == "Notes"
    assert all(Path(p).exists() for p in result["screenshots"])
    desktop.run([A(kind="close_window", window="Second")])
    assert "Second" not in [w.title for w in desktop.backend.windows()]


@pytest.mark.libreoffice
def test_office_application_with_file_dialog(desktop: DesktopSession, tmp_path: Path) -> None:
    import zipfile

    target = tmp_path / "letter.odt"
    desktop.run([
        A(kind="launch", app="soffice", args=["--norestore", "--nologo", "--nofirststartwizard", "--writer"], window="Writer", timeout=90),
        A(kind="wait", seconds=1.5),
        A(kind="type", text="Dear customer, your order has shipped."),
        A(kind="verify_text", text="your order has shipped", window="Writer"),
        A(kind="press", keys="ctrl+shift+s"),
        A(kind="file_dialog", path=str(target), window="Save"),
        A(kind="wait_window", window="letter"),
    ])  # fmt: skip
    with zipfile.ZipFile(target) as z:
        assert "your order has shipped" in z.read("content.xml").decode()


def test_only_listed_applications_open(desktop: DesktopSession) -> None:
    for app in ("python3", "/usr/bin/xterm", "bash"):
        with pytest.raises(PermissionDenied):
            desktop.run([A(kind="launch", app=app)])


def test_applications_do_not_inherit_secrets(
    desktop: DesktopSession, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-leak")
    desktop.run(
        [
            A(kind="launch", app="xterm", args=["-T", "Env", "-e", "sh", "-c", "env > env.txt; sleep 5"], window="Env"),
            A(kind="wait", seconds=0.5),
        ]
    )
    text = (tmp_path / "env.txt").read_text()
    assert "should-not-leak" not in text and "HOME=/tmp/genii-desktop-" in text


def test_a_terminal_is_not_allowed_by_default(tmp_path: Path) -> None:
    settings = Settings(home=tmp_path / "home", _env_file=None)  # type: ignore[call-arg]
    with (
        DesktopSession(create_backend(settings), tmp_path / "run", tmp_path) as session,
        pytest.raises(PermissionDenied),
    ):
        session.run([A(kind="launch", app="xterm")])


def test_consequential_words_need_level_four(desktop: DesktopSession) -> None:
    with pytest.raises(PermissionDenied, match="Level 4"):
        desktop.run([A(kind="click_text", text="Send payment")])


def test_a_failed_start_leaves_nothing_running(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    backend = X11Backend([])
    monkeypatch.setattr(backend, "_wait", lambda *_: False)
    with pytest.raises(TransientError, match="window manager"):
        backend.start()
    display = backend.display.removeprefix(":")
    assert display and not Path(f"/tmp/.X{display}-lock").exists() and backend._processes == []


def test_host_display_is_off_by_default(tmp_path: Path) -> None:
    with pytest.raises(GeniiError, match="switched off"):
        create_backend(Settings(home=tmp_path, _env_file=None), use_host_display=True)  # type: ignore[call-arg]
