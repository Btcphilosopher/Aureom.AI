#!/usr/bin/env python3
"""Create a managed engine: an isolated virtual environment containing the
Blender Foundation's official ``bpy`` wheel, under the AUREOM user-data
folder where the application discovers it automatically.

  python3.11 scripts/setup_bpy_engine.py --version 4.5.17     # Blender 4.5 LTS (needs Python 3.11)
  python3.13 scripts/setup_bpy_engine.py --version 5.2.5      # Blender 5.2 LTS (needs Python 3.13)

The interpreter running this script must be the Python version the chosen
``bpy`` release was built for (see https://pypi.org/project/bpy/). Using a
full Blender executable instead needs no setup: point AUREOM_ENGINE at it.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import venv
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
REQUIRED_PYTHON = {"4.2": (3, 11), "4.3": (3, 11), "4.4": (3, 11), "4.5": (3, 11), "5.0": (3, 11),
                   "5.1": (3, 13), "5.2": (3, 13), "5.3": (3, 13)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--version", default="4.5.17", help="bpy version, e.g. 4.5.17 or 5.2.5")
    ap.add_argument("--dest", help="target folder (default: <user data>/engines/bpy-<version>)")
    args = ap.parse_args()
    from aureom_cgi.engine.config import EngineConfig, probe_version, user_data_dir
    need = REQUIRED_PYTHON.get(".".join(args.version.split(".")[:2]))
    if need and sys.version_info[:2] != need:
        sys.exit(f"bpy {args.version} needs Python {need[0]}.{need[1]}; run this script with that interpreter "
                 f"(you are using {sys.version.split()[0]}).")
    dest = Path(args.dest) if args.dest else user_data_dir() / "engines" / f"bpy-{args.version}"
    print(f"creating {dest}")
    venv.EnvBuilder(with_pip=True, clear=False).create(dest)
    py = dest / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.check_call([str(py), "-m", "pip", "install", "--upgrade", "pip"])
    subprocess.check_call([str(py), "-m", "pip", "install", f"bpy=={args.version}"])
    info = probe_version(EngineConfig("bpy", str(py)))
    print(f"engine ready: Blender {info['blender_version_string']} (Python {info['python_version']}) at {py}")
    print("The application finds it automatically, or set AUREOM_ENGINE to that path.")


if __name__ == "__main__":
    main()
