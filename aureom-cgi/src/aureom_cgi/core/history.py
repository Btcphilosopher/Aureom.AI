"""Undo / redo history.

Every document mutation is a :class:`Command` holding entity-level patches
(before/after dictionaries). Undo applies the inverse patches; redo re-applies
them. Each application increments the document revision, so the engine
synchronisation layer (which keys derived state by revision and geometry
fingerprint) stays consistent with history automatically.

Continuous gestures (dragging a gizmo, scrubbing a numeric field) are grouped
with :meth:`History.begin_gesture` / :meth:`History.end_gesture` into one
undoable command: the earliest *before* and the latest *after* of each touched
entity are kept.

Bounds (documented in docs/UNDO.md): at most ``max_entries`` commands
(default 256) and ``max_bytes`` of serialised patch data (default 64 MiB). The
oldest commands are discarded first. A single command larger than the byte
limit is still applied and kept as the only undoable step.
"""
from __future__ import annotations

import itertools
import time
from dataclasses import dataclass, field
from typing import Callable

from .scene import ChangeSet, Document, Patch, SceneError

DEFAULT_MAX_ENTRIES = 256
DEFAULT_MAX_BYTES = 64 * 1024 * 1024
_ids = itertools.count(1)


@dataclass
class Command:
    label: str
    patches: list
    merge_key: str | None = None
    timestamp: float = 0.0
    serial: int = field(default_factory=lambda: next(_ids))
    size: int = 0

    def __post_init__(self):
        self.size = sum(p.byte_size() for p in self.patches)


def _merge_patches(first: list[Patch], second: list[Patch]) -> list[Patch]:
    merged: dict[tuple[str, str], Patch] = {}
    order: list[tuple[str, str]] = []
    for p in list(first) + list(second):
        key = (p.table, p.id)
        if key in merged:
            merged[key] = Patch(p.table, p.id, merged[key].before, p.after)
        else:
            merged[key] = Patch(p.table, p.id, p.before, p.after)
            order.append(key)
    return [merged[k] for k in order if merged[k].before != merged[k].after]


class History:
    def __init__(self, doc: Document, max_entries: int = DEFAULT_MAX_ENTRIES, max_bytes: int = DEFAULT_MAX_BYTES,
                 merge_window_s: float = 1.0, clock: Callable[[], float] = time.monotonic):
        self.doc = doc
        self.max_entries = max_entries
        self.max_bytes = max_bytes
        self.merge_window_s = merge_window_s
        self.clock = clock
        self.undo_stack: list[Command] = []
        self.redo_stack: list[Command] = []
        self._gesture: Command | None = None
        self._gesture_depth = 0
        self._saved_serial: int | None = None
        self._saved_revision_clean = True
        self._listeners: list[Callable[[], None]] = []
        self.trimmed = 0

    # ---------------------------------------------------------- listeners
    def subscribe(self, fn: Callable[[], None]) -> None:
        self._listeners.append(fn)

    def _notify(self):
        for fn in list(self._listeners):
            fn()

    # ---------------------------------------------------------- execution
    def execute(self, label: str, patches: list[Patch], merge_key: str | None = None) -> ChangeSet | None:
        patches = [p for p in patches if p.before != p.after]
        if not patches:
            return None
        cs = self.doc.apply_patches(patches, label)   # raises SceneError -> nothing recorded
        if self._gesture is not None:
            self._gesture.patches = _merge_patches(self._gesture.patches, patches)
            return cs
        now = self.clock()
        top = self.undo_stack[-1] if self.undo_stack else None
        if (merge_key and top is not None and top.merge_key == merge_key and not self.redo_stack
                and now - top.timestamp <= self.merge_window_s and top.serial != self._saved_serial):
            top.patches = _merge_patches(top.patches, patches)
            top.timestamp = now
            top.size = sum(p.byte_size() for p in top.patches)
            if not top.patches:
                self.undo_stack.pop()
        else:
            self._push(Command(label, patches, merge_key, now))
        self.redo_stack.clear()
        self._notify()
        return cs

    def _push(self, cmd: Command):
        self.undo_stack.append(cmd)
        self._trim()

    def _trim(self):
        total = sum(c.size for c in self.undo_stack)
        while len(self.undo_stack) > 1 and (len(self.undo_stack) > self.max_entries or total > self.max_bytes):
            dropped = self.undo_stack.pop(0)
            total -= dropped.size
            self.trimmed += 1

    def total_bytes(self) -> int:
        return sum(c.size for c in self.undo_stack) + sum(c.size for c in self.redo_stack)

    # ---------------------------------------------------------- gestures
    def begin_gesture(self, label: str) -> None:
        self._gesture_depth += 1
        if self._gesture is None:
            self._gesture = Command(label, [], None, self.clock())

    def end_gesture(self) -> Command | None:
        if self._gesture_depth == 0:
            return None
        self._gesture_depth -= 1
        if self._gesture_depth > 0:
            return None
        cmd, self._gesture = self._gesture, None
        if cmd is None or not cmd.patches:
            return None
        cmd.size = sum(p.byte_size() for p in cmd.patches)
        self._push(cmd)
        self.redo_stack.clear()
        self._notify()
        return cmd

    def cancel_gesture(self) -> None:
        """Abort an open gesture, restoring the state before it began."""
        if self._gesture is None:
            return
        cmd, self._gesture = self._gesture, None
        self._gesture_depth = 0
        if cmd.patches:
            self.doc.apply_patches([p.inverse() for p in reversed(cmd.patches)], f"Cancel {cmd.label}")
        self._notify()

    @property
    def in_gesture(self) -> bool:
        return self._gesture is not None

    # ---------------------------------------------------------- undo / redo
    def can_undo(self) -> bool:
        return bool(self.undo_stack) and self._gesture is None

    def can_redo(self) -> bool:
        return bool(self.redo_stack) and self._gesture is None

    def undo_label(self) -> str | None:
        return self.undo_stack[-1].label if self.undo_stack else None

    def redo_label(self) -> str | None:
        return self.redo_stack[-1].label if self.redo_stack else None

    def undo(self) -> ChangeSet | None:
        if not self.can_undo():
            return None
        cmd = self.undo_stack.pop()
        try:
            cs = self.doc.apply_patches([p.inverse() for p in reversed(cmd.patches)], f"Undo {cmd.label}")
        except SceneError:
            self.undo_stack.append(cmd)
            raise
        self.redo_stack.append(cmd)
        self._notify()
        return cs

    def redo(self) -> ChangeSet | None:
        if not self.can_redo():
            return None
        cmd = self.redo_stack.pop()
        try:
            cs = self.doc.apply_patches(cmd.patches, f"Redo {cmd.label}")
        except SceneError:
            self.redo_stack.append(cmd)
            raise
        self.undo_stack.append(cmd)
        self._trim()
        self._notify()
        return cs

    def clear(self) -> None:
        self.undo_stack.clear()
        self.redo_stack.clear()
        self._gesture = None
        self._gesture_depth = 0
        self._notify()

    # ---------------------------------------------------------- save state
    def mark_saved(self) -> None:
        self._saved_serial = self.undo_stack[-1].serial if self.undo_stack else None
        self._notify()

    @property
    def is_dirty(self) -> bool:
        top = self.undo_stack[-1].serial if self.undo_stack else None
        return top != self._saved_serial or self._gesture is not None
