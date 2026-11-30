"""Engine discovery and launch configuration.

Two supported engine kinds, both run as **separate processes**:

``blender``  An official Blender executable, launched with
             ``--background --factory-startup --disable-autoexec``.
``bpy``      A dedicated Python interpreter (its own virtual environment) with
             the official ``bpy`` wheel from the Blender Foundation installed.
             It is launched in isolated mode (``-I``). It is never the GUI's
             interpreter.

Resolution order: ``AUREOM_ENGINE`` (+ optional ``AUREOM_ENGINE_KIND``)
environment variables → user settings file → ``blender`` on ``PATH`` → common
install locations → managed engines under the user data directory.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path

if getattr(sys, "frozen", False):
    # PyInstaller build: the worker runs in Blender's interpreter from plain
    # source files shipped next to the frozen application (packaging/aureom_cgi.spec).
    PACKAGE_SRC = Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "worker_src"
else:
    PACKAGE_SRC = Path(__file__).resolve().parents[2]      # .../src
WORKER_SCRIPT = PACKAGE_SRC / "aureom_cgi" / "engine" / "blender_worker" / "worker_main.py"
MIN_BLENDER = (4, 2, 0)
TESTED_BLENDER = ("4.5.17 LTS", "5.2.5 LTS")


def user_data_dir() -> Path:
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    d = Path(os.environ.get("AUREOM_DATA_DIR", base / "AureomCGI"))
    d.mkdir(parents=True, exist_ok=True)
    return d


def settings_path() -> Path:
    return user_data_dir() / "settings.json"


def load_settings() -> dict:
    p = settings_path()
    try:
        return json.loads(p.read_text("utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_settings(data: dict) -> None:
    p = settings_path()
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2), "utf-8")
    os.replace(tmp, p)


@dataclass
class EngineConfig:
    kind: str                      # "blender" | "bpy"
    path: str
    extra_env: dict = field(default_factory=dict)
    source: str = ""

    def command(self, role: str = "worker", allow_debug: bool = False) -> list[str]:
        tail = ["--src", str(PACKAGE_SRC), "--role", role] + (["--allow-debug-ops"] if allow_debug else [])
        if self.kind == "blender":
            return [self.path, "--background", "--factory-startup", "--disable-autoexec", "--python-exit-code", "3",
                    "--python", str(WORKER_SCRIPT), "--"] + tail
        if self.kind == "bpy":
            return [self.path, "-I", str(WORKER_SCRIPT)] + tail
        raise ValueError(f"unknown engine kind {self.kind}")

    def environment(self) -> dict:
        env = dict(os.environ)
        for k in ("PYTHONPATH", "PYTHONHOME", "PYTHONSTARTUP"):
            env.pop(k, None)           # never leak the GUI's Python setup into the engine
        env["PYTHONUNBUFFERED"] = "1"
        env.update(self.extra_env)
        return env

    def describe(self) -> str:
        return f"{'Blender executable' if self.kind == 'blender' else 'bpy interpreter'}: {self.path}"


def _guess_kind(path: str) -> str:
    name = Path(path).name.lower()
    return "bpy" if name.startswith("python") else "blender"


def candidate_paths() -> list[tuple[str, str]]:
    out = []
    exe = shutil.which("blender")
    if exe:
        out.append(("blender", exe))
    system = platform.system()
    if system == "Darwin":
        out.append(("blender", "/Applications/Blender.app/Contents/MacOS/Blender"))
    elif system == "Windows":
        pf = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Blender Foundation"
        if pf.is_dir():
            for d in sorted(pf.glob("Blender*"), reverse=True):
                out.append(("blender", str(d / "blender.exe")))
    else:
        out += [("blender", "/snap/bin/blender"), ("blender", "/usr/bin/blender"), ("blender", "/opt/blender/blender")]
    engines = user_data_dir() / "engines"
    if engines.is_dir():
        for d in sorted(engines.iterdir(), reverse=True):
            py = d / ("Scripts/python.exe" if system == "Windows" else "bin/python")
            out.append(("bpy", str(py)))
    return out


def discover_engine() -> EngineConfig | None:
    env_path = os.environ.get("AUREOM_ENGINE")
    if env_path:
        return EngineConfig(os.environ.get("AUREOM_ENGINE_KIND") or _guess_kind(env_path), env_path, source="AUREOM_ENGINE")
    s = load_settings().get("engine")
    if s and s.get("path") and Path(s["path"]).exists():
        return EngineConfig(s.get("kind") or _guess_kind(s["path"]), s["path"], source="settings")
    for kind, p in candidate_paths():
        if Path(p).is_file() and os.access(p, os.X_OK):
            return EngineConfig(kind, p, source="auto-detected")
    return None


def probe_version(cfg: EngineConfig, timeout: float = 120.0) -> dict:
    """Run a disposable worker, ask ``hello`` and shut it down. Raises on
    failure. Used by setup checks; the GUI uses the long-lived client."""
    from .client import EngineClient
    client = EngineClient(cfg, role="probe", auto_restart=False)
    try:
        client.start()
        h = client.call("hello", {}, project_id="pr_0000000000000000", scene_revision=0, timeout=timeout)
        ver = tuple(h["blender_version"])
        h["supported"] = ver >= MIN_BLENDER
        return h
    finally:
        client.stop()
