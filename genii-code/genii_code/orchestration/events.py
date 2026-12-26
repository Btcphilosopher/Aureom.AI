"""The event bus. What happens is stored first and then sent to listeners, so a client can always catch up."""

from __future__ import annotations

import contextlib
import threading
from collections.abc import Callable

from genii_code.core.models import Event
from genii_code.project.store import Store

Listener = Callable[[Event], None]


class EventBus:
    def __init__(self, store: Store) -> None:
        self._store = store
        self._listeners: dict[int, Listener] = {}
        self._next = 0
        self._lock = threading.Lock()

    def publish(self, event: Event, *, transient: bool = False) -> Event:
        """`transient` events, such as pieces of live output, are not stored and carry sequence number 0."""
        if not transient:
            self._store.add_event(event)
        with self._lock:
            listeners = list(self._listeners.values())
        for listener in listeners:
            # A slow or closed client must not stop the work it is watching.
            with contextlib.suppress(Exception):
                listener(event)
        return event

    def subscribe(self, listener: Listener) -> Callable[[], None]:
        with self._lock:
            self._next += 1
            key = self._next
            self._listeners[key] = listener

        def unsubscribe() -> None:
            with self._lock:
                self._listeners.pop(key, None)

        return unsubscribe
