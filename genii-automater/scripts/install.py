#!/usr/bin/env python3
"""Sets up GENII AUTOMATER from a source checkout: environment, packages, browser, control centre, database.

    python3 scripts/install.py [--extras all] [--without-browser] [--without-frontend]

It works inside this folder (.venv, frontend/node_modules, .genii) and in Playwright's browser cache, can be
run again at any time, and leaves an existing .env as it is.
"""

from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
PYTHON = VENV / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def step(title: str, *command: str | Path, cwd: Path = ROOT) -> bool:
    print(f"\n== {title}", flush=True)
    done = subprocess.run([str(c) for c in command], cwd=cwd)
    if done.returncode:
        print(f"   failed: {' '.join(map(str, command))}", file=sys.stderr)
    return done.returncode == 0


def main() -> int:
    parse = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parse.add_argument("--extras", default="all", help="optional parts to install, e.g. all,neural or none")
    parse.add_argument("--without-browser", action="store_true")
    parse.add_argument("--without-frontend", action="store_true")
    a = parse.parse_args()
    if sys.version_info < (3, 12):  # noqa: UP036 - this is where an older Python is told so
        print(f"Python 3.12 or newer is needed; this is {sys.version.split()[0]}", file=sys.stderr)
        return 1

    if not PYTHON.exists():
        print("== Creating .venv", flush=True)
        venv.create(VENV, with_pip=True)
    extras = "" if a.extras in ("", "none") else f"[{a.extras}]"
    if not step("Installing the package", PYTHON, "-m", "pip", "install", "--quiet", "-e", f".{extras}"):
        return 1

    unfinished = []
    if not a.without_browser and not step("Installing the browser", PYTHON, "-m", "playwright", "install", "chromium"):
        unfinished.append(
            f"browser automation: run {PYTHON.parent.relative_to(ROOT) / 'playwright'} install --with-deps chromium"
        )
    if not a.without_frontend:
        npm = shutil.which("npm")
        if npm is None:
            unfinished.append("the control centre: install Node.js 20 or newer and run this again")
        elif not (
            step(
                "Installing the control centre's packages", npm, "ci", "--no-fund", "--no-audit", cwd=ROOT / "frontend"
            )
            and step("Building the control centre", npm, "run", "build", cwd=ROOT / "frontend")
        ):
            unfinished.append("the control centre: 'npm ci && npm run build' in frontend did not succeed")

    if not (ROOT / ".env").exists():
        shutil.copy(ROOT / ".env.example", ROOT / ".env")
        print("\n== Created .env from .env.example")
    print("\n== Checking the installation", flush=True)
    healthy = subprocess.run([str(PYTHON), "-m", "genii_automater.main", "doctor"], cwd=ROOT).returncode == 0
    for u in unfinished:
        print(f"Not finished: {u}")
    scripts = PYTHON.parent.relative_to(ROOT)
    print(f"\nStart with:\n  {scripts / 'genii-automater'} serve\n  {scripts / 'genii-automater'} demo b --approve")
    return 0 if healthy and not unfinished else 1


if __name__ == "__main__":
    sys.exit(main())
