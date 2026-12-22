#!/usr/bin/env python3
"""Checks this installation. The same as ``genii-automater doctor``, for when the command is not on the path."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def main() -> int:
    own = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    python = str(own) if own.exists() else sys.executable
    done = subprocess.run([python, "-m", "genii_automater.main", "doctor", *sys.argv[1:]], cwd=ROOT)
    if done.returncode and not own.exists():
        print("If the package is not installed yet, run: python3 scripts/install.py", file=sys.stderr)
    return done.returncode


if __name__ == "__main__":
    sys.exit(main())
