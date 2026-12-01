"""Application context shared by pages and dialogs."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from ..core.backend import LocalChannel
from ..core.isolation import Callbacks
from ..core.service import CipherService
from ..core.store import Store
from .common import ClipboardGuard, PassphraseBroker


class AppEvents(QObject):
    keys_changed = Signal()
    contacts_changed = Signal()
    activity_changed = Signal()
    message = Signal(str)
    navigate = Signal(str, object)  # page name, payload (e.g. list of files)


@dataclass
class AppContext:
    service: CipherService
    store: Store
    broker: PassphraseBroker
    clipboard: ClipboardGuard
    events: AppEvents
    demo_info: dict | None = None

    def channel(self, callbacks: Callbacks | None = None) -> LocalChannel:
        """In-process channel for trusted key-management operations."""
        provider = self.broker.ask if self.service.passphrase_mode == "loopback" else None
        return LocalChannel(passphrase=provider, cancel_event=callbacks.cancel_event if callbacks else None)

    def own_keys(self):
        return self.service.keys.own_keys()
