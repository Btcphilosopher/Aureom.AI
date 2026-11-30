# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry script for the AUREOM Blender worker.

Launched by the application, never imported by it:

  blender --background --factory-startup --disable-autoexec --python-exit-code 3 \
          --python worker_main.py -- --src <src-dir> [--role R] [--allow-debug-ops]
or, with a dedicated interpreter that has the official ``bpy`` module:
  <bpy-python> -I worker_main.py --src <src-dir> [--role R]
"""
import os
import sys


def _args():
    argv = sys.argv
    return argv[argv.index("--") + 1:] if "--" in argv else argv[1:]


def _bootstrap():
    args = _args()
    if "--src" not in args:
        sys.stderr.write("aureom worker: --src <dir> is required\n")
        sys.exit(2)
    src = os.path.abspath(args[args.index("--src") + 1])
    if src not in sys.path:
        sys.path.insert(0, src)
    # Claim the protocol channel before bpy is imported, so that nothing Blender
    # prints during start-up can reach the protocol stream.
    sys.stdout.flush()
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    channel = os.fdopen(proto_fd, "wb", buffering=0)
    from aureom_cgi.engine.blender_worker import server
    server.main(args, channel)


if __name__ == "__main__":
    _bootstrap()
