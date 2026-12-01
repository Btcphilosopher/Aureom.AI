"""Supervised execution of OpenPGP operations in a separate process.

Why a separate process?

1. **Reliable cancellation.**  A cancelled operation is first asked to stop
   (the data callbacks raise at the next block).  If it does not stop within
   a grace period the worker's process group is killed.
2. **Containment of a GPGME defect.**  With GPGME 1.18 (as shipped in Ubuntu
   24.04) we observed that when gpg exits before consuming all of its input -
   e.g. a corrupted or foreign ciphertext of several megabytes - GPGME busy-
   loops in ``poll()`` on the closed pipe (POLLERR is never handled) and the
   call never returns; ``gpgme_cancel_async`` does not break the loop.  The
   supervisor watches gpg's ``FAILURE gpg-exit`` status line and terminates
   the worker if GPGME has not returned shortly afterwards, then reports the
   failure from gpg's own status lines.
3. **Separation.**  The UI process never runs GPGME data loops itself.

The protocol over the pipe (parent <-> child) is a small set of tuples:
``progress``, ``status``, ``passphrase`` (request/response), ``cancel``,
``result`` and ``error``.  In loopback passphrase mode the passphrase
crosses this local pipe once per request; it is never written to disk,
logged, or placed on a command line.
"""

from __future__ import annotations

import logging
import multiprocessing as mp
import os
import signal
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

from .backend import Backend, BackendConfig, Channel
from .errors import (
    BackendError,
    BackendStalled,
    DecryptionFailed,
    LCError,
    NoSecretKey,
    OperationCancelled,
)
from .models import PassphraseRequest

log = logging.getLogger(__name__)

CANCEL_GRACE_SECONDS = 3.0
STALL_GRACE_SECONDS = 3.0
PROGRESS_INTERVAL = 0.1


@dataclass
class Callbacks:
    progress: Callable[[int, int | None, str], None] | None = None
    passphrase: Callable[[PassphraseRequest], str | None] | None = None
    cancel_event: threading.Event | None = None
    status: Callable[[str, str], None] | None = None


# --------------------------------------------------------------------------
# Child side
# --------------------------------------------------------------------------

class _ChildChannel(Channel):
    def __init__(self, conn):
        self.conn = conn
        self._cancelled = False
        self._last_progress = 0.0

    @property
    def cancelled(self):  # type: ignore[override]
        if not self._cancelled and self.conn.poll():
            msg = self.conn.recv()
            if msg and msg[0] == "cancel":
                self._cancelled = True
        return self._cancelled

    def progress(self, done, total, phase):
        now = time.monotonic()
        if now - self._last_progress >= PROGRESS_INTERVAL or (total is not None and done >= total):
            self._last_progress = now
            self.conn.send(("progress", done, total, phase))

    def status(self, keyword, args):
        self.conn.send(("status", keyword, args))

    def passphrase(self, request):
        self.conn.send(("passphrase", request))
        while True:
            msg = self.conn.recv()
            if msg[0] == "passphrase":
                return msg[1]
            if msg[0] == "cancel":
                self._cancelled = True
                return None


def _child_entry(conn, op_name: str, config: BackendConfig, kwargs: dict) -> None:
    if os.name == "posix":
        try:
            os.setpgrp()  # own process group so gpg children can be stopped together
        except OSError:
            pass
        signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        from . import ops  # imported in the child only
        from . import service_ops  # noqa: F401  (registers additional operations)
        func = ops.OPERATIONS.get(op_name)
        if func is None:
            raise BackendError(f"Unknown operation {op_name!r}")
        channel = _ChildChannel(conn)
        backend = Backend(config, channel)
        result = func(backend, channel, **kwargs)
        conn.send(("result", result))
    except LCError as e:
        conn.send(("error", e))
    except BaseException as e:  # never leak arbitrary exception text unredacted
        conn.send(("error", BackendError("Unexpected error in the cryptographic worker.",
                                         diagnostic=f"{type(e).__name__}: {e}")))
    finally:
        try:
            conn.close()
        except Exception:
            pass


# --------------------------------------------------------------------------
# Parent side
# --------------------------------------------------------------------------

def _stall_error(statuses: list[tuple[str, str]], op_name: str) -> LCError:
    kws = {k for k, _ in statuses}
    diag = "; ".join(f"{k} {a}".strip() for k, a in statuses[-12:])
    note = (" GnuPG had already finished with an error, but GPGME did not return; the worker process "
            "was terminated.")
    if "NO_SECKEY" in kws and "BEGIN_DECRYPTION" not in kws:
        return NoSecretKey("This data is not encrypted to any secret key in this keyring, so it cannot be "
                           "decrypted here." + note, diagnostic=diag)
    if op_name.startswith("decrypt"):
        return DecryptionFailed("Decryption FAILED: GnuPG stopped with an error before finishing - the data is "
                                "corrupted, truncated or modified, or it is not encrypted to a key you hold. "
                                "Any partial output was discarded." + note, diagnostic=diag)
    return BackendStalled("GnuPG reported a failure." + note, diagnostic=diag)


def _kill(proc) -> None:
    if not proc.is_alive():
        return
    try:
        if os.name == "posix":
            os.killpg(proc.pid, signal.SIGKILL)
        else:  # pragma: no cover
            proc.kill()
    except (ProcessLookupError, PermissionError):
        try:
            proc.kill()
        except Exception:
            pass
    proc.join(timeout=5)


def run_isolated(op_name: str, config: BackendConfig, kwargs: dict[str, Any],
                 callbacks: Callbacks | None = None, *, stall_grace: float = STALL_GRACE_SECONDS,
                 cancel_grace: float = CANCEL_GRACE_SECONDS) -> Any:
    """Run ``ops.OPERATIONS[op_name](backend, channel, **kwargs)`` in a worker
    process and return its result (or raise its error)."""
    cb = callbacks or Callbacks()
    ctx = mp.get_context("spawn")
    parent_conn, child_conn = ctx.Pipe(duplex=True)
    proc = ctx.Process(target=_child_entry, args=(child_conn, op_name, config, kwargs), daemon=True,
                       name=f"lc-worker-{op_name}")
    proc.start()
    child_conn.close()
    statuses: list[tuple[str, str]] = []
    failure_at: float | None = None
    cancel_at: float | None = None
    try:
        while True:
            if cb.cancel_event is not None and cb.cancel_event.is_set() and cancel_at is None:
                cancel_at = time.monotonic()
                try:
                    parent_conn.send(("cancel",))
                except (BrokenPipeError, OSError):
                    pass
            if cancel_at is not None and time.monotonic() - cancel_at > cancel_grace:
                _kill(proc)
                raise OperationCancelled("Operation cancelled (worker stopped).")
            if failure_at is not None and time.monotonic() - failure_at > stall_grace:
                log.warning("GPGME did not return after gpg exited (%s); terminating worker", op_name)
                _kill(proc)
                raise _stall_error(statuses, op_name)
            try:
                ready = parent_conn.poll(0.05)
            except (EOFError, OSError):
                ready = True
            if not ready:
                if not proc.is_alive():
                    # Drain anything left, then report the unexpected exit.
                    if parent_conn.poll(0):
                        continue
                    raise BackendError("The cryptographic worker process ended unexpectedly.",
                                       diagnostic=f"exit code {proc.exitcode}")
                continue
            try:
                msg = parent_conn.recv()
            except (EOFError, OSError):
                proc.join(timeout=2)
                if cancel_at is not None:
                    raise OperationCancelled("Operation cancelled.")
                raise BackendError("The cryptographic worker process ended unexpectedly.",
                                   diagnostic=f"exit code {proc.exitcode}") from None
            kind = msg[0]
            if kind == "progress":
                if cb.progress:
                    cb.progress(msg[1], msg[2], msg[3])
            elif kind == "status":
                statuses.append((msg[1], msg[2]))
                if cb.status:
                    cb.status(msg[1], msg[2])
                if msg[1] == "FAILURE" and msg[2].startswith("gpg-exit"):
                    failure_at = time.monotonic()
            elif kind == "passphrase":
                failure_at = None
                answer = None
                if cb.passphrase is not None and cancel_at is None:
                    answer = cb.passphrase(msg[1])
                parent_conn.send(("passphrase", answer))
            elif kind == "result":
                return msg[1]
            elif kind == "error":
                raise msg[1]
    finally:
        if proc.is_alive():
            proc.join(timeout=2)
        _kill(proc)
        parent_conn.close()
