# SPDX-License-Identifier: GPL-3.0-or-later
"""Request loop of the Blender worker.

The protocol channel is a private duplicate of the original stdout; fd 1 is
then redirected to stderr so that Blender's own C-level console output can
never interleave with protocol messages. All protocol lines additionally carry
the protocol marker.
"""
from __future__ import annotations

import json
import os
import queue
import sys
import threading
import traceback

import bpy

from .. import protocol as P
from .handlers import HANDLERS, Cancelled, WorkerError


class Server:
    def __init__(self, channel, allow_debug: bool, role: str):
        self.channel = channel
        self.allow_debug = allow_debug
        self.role = role
        self.inbox: "queue.Queue[dict | None]" = queue.Queue()
        self.cancelled: set[str] = set()
        self._lock = threading.Lock()
        self.current: str | None = None
        self.parent_gone = False

    def send(self, msg: dict):
        data = P.encode(msg, marker=True)
        with self._lock:
            self.channel.write(data)
            self.channel.flush()

    def _reader(self):
        stream = sys.stdin.buffer
        for raw in stream:
            try:
                msg = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self.send(P.event("log", {"level": "error", "message": "received a malformed message line"}))
                continue
            kind = msg.get("kind")
            if kind == P.CANCEL:
                self.cancelled.add(str(msg.get("request_id")))
            elif kind == P.SHUTDOWN:
                self.inbox.put(None)
                return
            else:
                self.inbox.put(msg)
        self.parent_gone = True     # stdin closed: parent went away -> stop at next check
        self.inbox.put(None)

    def run(self):
        threading.Thread(target=self._reader, name="aureom-stdin", daemon=True).start()
        self.send(P.event("ready", {"pid": os.getpid(), "role": self.role, "blender": bpy.app.version_string,
                                    "protocol": P.PROTOCOL}))
        while True:
            msg = self.inbox.get()
            if msg is None:
                break
            self.handle(msg)
        self.send(P.event("bye", {"pid": os.getpid()}))

    def handle(self, msg: dict):
        try:
            req = P.parse_request(msg)
        except P.ProtocolError as e:
            self.send(P.failure(msg, e.code, str(e)))
            return
        if req.operation in P.DEBUG_OPERATIONS and not self.allow_debug:
            self.send(P.failure(req, P.E_UNSUPPORTED, f"{req.operation} is only available in test mode"))
            return
        if req.request_id in self.cancelled:
            self.send(P.failure(req, P.E_CANCELLED, "cancelled before it started"))
            return
        self.send(P.reply(P.ACK, req, worker_pid=os.getpid()))
        ctx = Context(self, req)
        self.current = req.request_id
        try:
            data = HANDLERS[req.operation](ctx, req.params)
            self.send(P.reply(P.RESULT, req, data=data))
        except Cancelled:
            self.send(P.failure(req, P.E_CANCELLED, "cancelled by the application"))
        except WorkerError as e:
            self.send(P.failure(req, e.code, e.message, e.details))
        except Exception as e:  # engine bug or Blender error: report, keep serving
            self.send(P.failure(req, P.E_ENGINE, f"{type(e).__name__}: {e}", {"traceback": traceback.format_exc()[-8000:]}))
        finally:
            self.current = None
            self.cancelled.discard(req.request_id)


class Context:
    def __init__(self, server: Server, req: P.Request):
        self.server, self.req = server, req

    def progress(self, fraction: float, message: str = "", data=None):
        self.server.send(P.reply(P.PROGRESS, self.req, fraction=max(0.0, min(1.0, float(fraction))), message=message,
                                 data=data))

    def check_cancel(self):
        if self.req.request_id in self.server.cancelled or self.server.parent_gone:
            raise Cancelled()


def open_channel():
    """Duplicate stdout for the protocol; send fd 1 (C prints) to stderr."""
    sys.stdout.flush()
    proto_fd = os.dup(1)
    os.dup2(2, 1)
    return os.fdopen(proto_fd, "wb", buffering=0)


def configure_blender():
    """Factory state, no automatic script execution."""
    prefs = bpy.context.preferences
    prefs.filepaths.use_scripts_auto_execute = False
    try:
        bpy.ops.wm.read_factory_settings(use_empty=True)
    except Exception:
        pass
    bpy.context.preferences.filepaths.use_scripts_auto_execute = False


def main(argv: list[str], channel=None):
    import argparse
    ap = argparse.ArgumentParser(prog="aureom-blender-worker")
    ap.add_argument("--role", default="worker")
    ap.add_argument("--allow-debug-ops", action="store_true")
    args, _ = ap.parse_known_args(argv)
    channel = channel or open_channel()
    configure_blender()
    Server(channel, args.allow_debug_ops, args.role).run()
