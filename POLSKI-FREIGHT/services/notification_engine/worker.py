"""Background worker: notification delivery and scheduled platform jobs.

    python -m services.notification_engine.worker

Any number of workers may run; a PostgreSQL advisory lock lets one at a time do each job.
"""

import logging
import os
import signal
import smtplib
import threading
import time
import zlib
from collections.abc import Callable
from email.message import EmailMessage

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from backend.core.config import settings
from backend.core.db import SessionLocal, now
from backend.core.events import publish
from backend.core.models import CompanyAccount, Notification, Role, User
from backend.freight.contracts import expire_due
from backend.matching.router import run_automatic
from backend.shipments import documents, tracking
from services.notification_engine.simulator import advance_vehicles
from services.notification_engine.templates import render

log = logging.getLogger("polski_freight.worker")
stopping = threading.Event()


def _send_email(recipients: list[User], code: str, data: dict[str, str]) -> None:
    host = os.environ.get("PF_SMTP_HOST")
    if not host:
        return
    with smtplib.SMTP(host, int(os.environ.get("PF_SMTP_PORT", "587")), timeout=15) as server:
        server.starttls()
        if user := os.environ.get("PF_SMTP_USER"):
            server.login(user, os.environ["PF_SMTP_PASSWORD"])
        for person in recipients:
            subject, body = render(code, data, person.locale)
            message = EmailMessage()
            message["Subject"], message["To"] = subject, person.email
            message["From"] = os.environ.get("PF_SMTP_FROM") or "POLSKI FREIGHT <no-reply@localhost>"
            message.set_content(body)
            server.send_message(message)


def deliver(db: Session, batch: int = 100) -> int:
    """Pushes to connected clients and, when SMTP is configured, e-mails the company's managers."""
    rows = db.scalars(
        select(Notification).where(Notification.sent_at.is_(None)).order_by(Notification.created_at).limit(batch)
    ).all()
    for row in rows:
        managers = db.scalars(
            select(User)
            .join(CompanyAccount, CompanyAccount.user_id == User.id)
            .join(Role, Role.id == CompanyAccount.role_id)
            .where(CompanyAccount.company_id == row.company_id, Role.code != "driver", User.is_active)
        ).all()
        try:
            _send_email(list(managers), row.code, row.data)
        except (OSError, smtplib.SMTPException):
            log.warning("e-mail delivery failed; it will be retried", exc_info=True)
            break
        row.sent_at = now()
        publish(db, {row.company_id}, {"type": "notification", "code": row.code, "data": row.data})
    return len(rows)


JOBS: list[tuple[str, int, Callable[[Session], object]]] = [
    # name, seconds between runs, job
    ("notifications", 5, deliver),
    ("expire_listings", 60, expire_due),
    ("automatic_matching", 60, run_automatic),
    ("gps_retention", 3600, tracking.purge_expired),
    ("document_retention", 86400, documents.purge_expired),
]


def run_job(name: str, job: Callable[[Session], object]) -> None:
    with SessionLocal() as db:
        # Released with the transaction, so a crashed worker cannot hold it.
        if not db.scalar(select(func.pg_try_advisory_xact_lock(zlib.crc32(name.encode())))):
            return
        result = job(db)
        db.commit()
        if result and result != {"proposed": 0, "contracted": 0}:
            log.info("%s: %s", name, result)


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(message)s")
    for number in (signal.SIGTERM, signal.SIGINT):
        signal.signal(number, lambda *_: stopping.set())
    jobs = list(JOBS)
    if settings().simulate_telematics:
        jobs.append(("telematics_simulation", 10, advance_vehicles))
    due = dict.fromkeys((name for name, *_ in jobs), 0.0)
    log.info("worker started: %s", ", ".join(due))
    while not stopping.wait(1):
        for name, interval, job in jobs:
            if time.monotonic() < due[name]:
                continue
            due[name] = time.monotonic() + interval
            try:
                run_job(name, job)
            except Exception:
                log.exception("job %s failed", name)


if __name__ == "__main__":
    main()
