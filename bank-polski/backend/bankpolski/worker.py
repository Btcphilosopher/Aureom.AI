"""Background process: relays the outbox to the event queue and runs the clearing sessions of the day."""
import logging
import time
from datetime import datetime
from zoneinfo import ZoneInfo

from . import app as _app  # noqa: F401 - registers every approval executor
from .services.payments import service as payments
from .services.payments.rails import Elixir
from .shared.auth import load_principal
from .shared.db import transaction
from .shared.events import relay_outbox

log = logging.getLogger("bankpolski.worker")
SESSIONS = {"ELIXIR": Elixir.sessions, "SEPA": ("09:00", "13:00", "16:00"), "SWIFT": ("10:00", "12:00", "14:00", "16:00")}


def system_user():
    with transaction() as db:
        return load_principal(db, db.need("SELECT id FROM iam.users WHERE username='system'")["id"])


def due_sessions(last: str, now: str) -> list[str]:
    return [rail for rail, times in SESSIONS.items() if any(last < t <= now for t in times)]


def main():
    user, last = system_user(), f"{datetime.now(ZoneInfo('Europe/Warsaw')):%H:%M}"
    log.info("worker started")
    while True:
        try:
            while relay_outbox():
                pass
            now = f"{datetime.now(ZoneInfo('Europe/Warsaw')):%H:%M}"
            for rail in due_sessions(last, now):
                with transaction(user, "payments") as db:
                    log.info("clearing session %s", payments.run_session(db, rail))
            last = now
        except Exception:  # keep running; the outbox and payments keep their state
            log.exception("worker iteration failed")
        time.sleep(2)


if __name__ == "__main__":
    main()
