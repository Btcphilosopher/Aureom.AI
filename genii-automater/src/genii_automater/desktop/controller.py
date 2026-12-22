"""Operating-system layer: one interface, one implementation per platform.

The supported implementation drives applications in a private X11 display (Xvfb), so automation never
sees or touches the user's own screen, keyboard or clipboard. That isolates the *display*; the
applications still run as the current operating-system user. Run the worker in a container or virtual
machine when they must also be kept away from its files and network.
"""

from __future__ import annotations

import os
import platform
import shutil
import signal
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Protocol

from PIL import Image
from pydantic import BaseModel

from ..config import Settings
from ..core.errors import NotConfigured, NotFound, PermissionDenied, StepTimeout, TransientError


class Window(BaseModel):
    id: str
    title: str
    x: int
    y: int
    width: int
    height: int
    dialog: bool = False
    active: bool = False


class DesktopBackend(Protocol):
    """What a platform has to provide."""

    def start(self) -> None: ...
    def stop(self) -> None: ...
    def launch(self, app: str, args: list[str], cwd: Path) -> None: ...
    def windows(self) -> list[Window]: ...
    def activate(self, window_id: str) -> None: ...
    def close_window(self, window_id: str) -> None: ...
    def screenshot(self) -> Image.Image: ...
    def type_text(self, text: str) -> None: ...
    def press(self, combo: str) -> None: ...
    def click(self, x: int, y: int, *, button: int = 1, count: int = 1) -> None: ...
    def get_clipboard(self) -> str: ...
    def set_clipboard(self, text: str) -> None: ...


X11_TOOLS = ("Xvfb", "xdotool", "xclip", "xprop", "openbox")


def availability(settings: Settings) -> tuple[bool, str]:
    """Whether desktop steps can run here, and why not."""
    if not settings.desktop_enabled:
        return False, "desktop automation is switched off (GENII_DESKTOP_ENABLED=false)"
    if platform.system() != "Linux":
        return False, (
            f"there is no isolated desktop for {platform.system()} yet; run the worker on Linux or in a Linux container"
        )
    missing = [t for t in X11_TOOLS if shutil.which(t) is None]
    if missing:
        return False, f"missing system tools: {', '.join(missing)}"
    return True, "isolated virtual display (Xvfb)"


def create_backend(settings: Settings, *, use_host_display: bool = False) -> DesktopBackend:
    ok, reason = availability(settings)
    if not ok:
        raise NotConfigured(f"desktop automation is not available: {reason}")
    if use_host_display and not settings.desktop_allow_host_display:
        raise PermissionDenied(
            "using the visible desktop is switched off; an administrator can allow it with GENII_DESKTOP_ALLOW_HOST_DISPLAY=true"
        )
    return X11Backend(
        settings.desktop_allowed_apps, host_display=os.environ.get("DISPLAY") if use_host_display else None
    )


class X11Backend:
    def __init__(self, allowed_apps: list[str], *, host_display: str | None = None, size: str = "1280x900") -> None:
        self.allowed = set(allowed_apps)
        self.display = host_display or ""
        self._private = host_display is None
        self._size = size
        self._processes: list[subprocess.Popen[bytes]] = []
        self._home: tempfile.TemporaryDirectory[str] | None = None

    @property
    def _env(self) -> dict[str, str]:
        """A minimal environment. GENII's own settings and API keys are not passed on to applications."""
        assert self._home is not None
        keep = {k: v for k, v in os.environ.items() if k in ("PATH", "LANG", "LC_ALL", "TZ")}
        return {**keep, "DISPLAY": self.display, "HOME": self._home.name, "XDG_RUNTIME_DIR": self._home.name,
                "NO_AT_BRIDGE": "1", "SAL_USE_VCLPLUGIN": "gen"}  # fmt: skip

    def start(self) -> None:
        self._home = tempfile.TemporaryDirectory(prefix="genii-desktop-", ignore_cleanup_errors=True)
        if not self._private:
            return
        try:
            self._start_display()
        except BaseException:
            self.stop()  # leave nothing running behind a failed start
            raise

    def _start_display(self) -> None:
        read, write = os.pipe()
        self._spawn(
            # Without -noreset the server restarts when its last client leaves, which can cut off the window manager.
            ["Xvfb", "-displayfd", str(write), "-screen", "0", f"{self._size}x24", "-nolisten", "tcp", "-noreset"],
            pass_fds=(write,),
        )
        os.close(write)
        with os.fdopen(read) as fh:
            number = fh.readline().strip()  # Xvfb picks a free display and reports it once it accepts clients
        if not number:
            raise TransientError("the virtual display did not start")
        self.display = f":{number}"
        self._spawn(["openbox"])
        if not self._wait(lambda: "window id" in self._run("xprop", "-root", "_NET_SUPPORTING_WM_CHECK"), 10):
            raise TransientError("the window manager did not start")

    def stop(self) -> None:
        for p in reversed(self._processes):
            if p.poll() is None:
                try:
                    os.killpg(p.pid, signal.SIGTERM)
                    p.wait(4)
                except (ProcessLookupError, PermissionError):
                    pass
                except subprocess.TimeoutExpired:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait(4)
        self._processes.clear()
        if self._home:
            self._home.cleanup()

    def _spawn(self, command: list[str], cwd: Path | None = None, pass_fds: tuple[int, ...] = ()) -> None:
        self._processes.append(
            subprocess.Popen(
                command, env=self._env, cwd=cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL, start_new_session=True, pass_fds=pass_fds,
            )
        )  # fmt: skip

    def _run(self, *command: str, text: str | None = None, check: bool = False) -> str:
        try:
            done = subprocess.run(
                command, env=self._env, input=text.encode() if text is not None else None, capture_output=True, timeout=20,
            )  # fmt: skip
        except subprocess.TimeoutExpired:
            raise StepTimeout(f"{command[0]} did not answer") from None
        if check and done.returncode:
            raise TransientError(f"{command[0]} failed: {done.stderr.decode(errors='replace').strip()[:200]}")
        return done.stdout.decode("utf-8", errors="replace")

    @staticmethod
    def _wait(condition: object, seconds: float) -> bool:
        deadline = time.monotonic() + seconds
        while time.monotonic() < deadline:
            if condition():  # type: ignore[operator]
                return True
            time.sleep(0.1)
        return False

    def launch(self, app: str, args: list[str], cwd: Path) -> None:
        if app not in self.allowed or "/" in app:
            raise PermissionDenied(f"'{app}' is not on the list of applications that automation may open")
        path = shutil.which(app)
        if path is None:
            raise NotFound(f"'{app}' is not installed")
        self._spawn([path, *args], cwd=cwd)

    def windows(self) -> list[Window]:
        ids = self._run("xdotool", "search", "--onlyvisible", "--name", ".").split()
        active = self._run("xdotool", "getactivewindow").strip()
        out = []
        for wid in dict.fromkeys(ids):
            title = self._run("xdotool", "getwindowname", wid).strip()
            shape = dict(
                line.split("=", 1) for line in self._run("xdotool", "getwindowgeometry", "--shell", wid).splitlines() if "=" in line
            )  # fmt: skip
            props = self._run("xprop", "-id", wid, "_NET_WM_WINDOW_TYPE", "WM_TRANSIENT_FOR", "WM_CLASS")
            if not title or not shape or "WM_CLASS" not in props or "not found" in props.split("WM_CLASS", 1)[1]:
                continue
            width, height = int(shape["WIDTH"]), int(shape["HEIGHT"])
            if width < 20 or height < 20:
                continue
            out.append(
                Window(
                    id=wid, title=title, x=int(shape["X"]), y=int(shape["Y"]), width=width, height=height, active=wid == active,
                    dialog="_DIALOG" in props or "WM_TRANSIENT_FOR(WINDOW)" in props,
                )
            )  # fmt: skip
        return out

    def activate(self, window_id: str) -> None:
        self._run("xdotool", "windowactivate", "--sync", window_id, check=True)

    def close_window(self, window_id: str) -> None:
        self._run("xdotool", "windowclose", window_id)

    def screenshot(self) -> Image.Image:
        from PIL import ImageGrab

        return ImageGrab.grab(xdisplay=self.display).convert("RGB")

    def type_text(self, text: str) -> None:
        for i, line in enumerate(text.split("\n")):
            if i:
                self.press("Return")
            if line:
                self._run("xdotool", "type", "--clearmodifiers", "--delay", "12", "--", line, check=True)

    def press(self, combo: str) -> None:
        self._run("xdotool", "key", "--clearmodifiers", "--", combo, check=True)

    def click(self, x: int, y: int, *, button: int = 1, count: int = 1) -> None:
        self._run(
            "xdotool",
            "mousemove",
            "--sync",
            str(x),
            str(y),
            "click",
            "--repeat",
            str(count),
            "--delay",
            "90",
            str(button),
            check=True,
        )

    def get_clipboard(self) -> str:
        return self._run("xclip", "-selection", "clipboard", "-o")

    def set_clipboard(self, text: str) -> None:
        # xclip stays alive to serve the selection, so its output must not be captured.
        done = subprocess.run(
            ["xclip", "-selection", "clipboard", "-i"], input=text.encode(), env=self._env, timeout=10,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )  # fmt: skip
        if done.returncode:
            raise TransientError("the clipboard could not be set")
