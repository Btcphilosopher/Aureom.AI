"""Marshals session callbacks (some from engine reader threads) onto the Qt
GUI thread via queued signals."""
from __future__ import annotations

from PySide6.QtCore import QObject, Signal


class Bridge(QObject):
    document_changed = Signal(object)        # ChangeSet
    document_replaced = Signal()
    history_changed = Signal()
    selection_changed = Signal()
    frame_changed = Signal(int)
    status = Signal(str, object)             # session/engine status events
    job_updated = Signal(object)             # RenderJob
    geometry_updated = Signal(object)        # set of object ids
    preview_finished = Signal(object)        # RequestHandle
    log = Signal(str, str, str)              # source, level, line

    def __init__(self, session):
        super().__init__()
        self.session = session
        self.alive = True
        session.log = lambda src, lvl, line: self._emit(self.log, src, lvl, line)
        session.status_listeners.append(lambda st, info: self._emit(self.status, st, info))
        session.job_listeners.append(lambda job: self._emit(self.job_updated, job))
        session.doc_listeners.append(self._replaced)
        session.selection.listeners.append(lambda: self._emit(self.selection_changed))
        session.sync.listeners.append(lambda ids: self._emit(self.geometry_updated, ids))
        self.destroyed.connect(self.detach)
        self._hook_document()

    def _emit(self, signal, *args):
        if not self.alive:
            return
        try:
            signal.emit(*args)
        except RuntimeError:          # Qt object already deleted during shutdown
            self.alive = False

    def detach(self, *_):
        self.alive = False

    def _hook_document(self):
        self.session.doc.subscribe(lambda cs: self._emit(self.document_changed, cs))
        self.session.history.subscribe(lambda: self._emit(self.history_changed))

    def _replaced(self):
        self._hook_document()
        self._emit(self.document_replaced)
