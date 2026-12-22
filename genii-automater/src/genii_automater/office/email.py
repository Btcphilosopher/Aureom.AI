"""Email workflows over interchangeable providers.

Reading, drafting and sending are separate capabilities. ``send`` is only ever called by the Level 4
email step after an approval for that exact message.
"""

from __future__ import annotations

import hashlib
import imaplib
import mailbox
import re
import smtplib
import ssl
import time
from base64 import b64encode
from collections import Counter
from datetime import UTC, date, datetime, timedelta
from email import message_from_bytes, policy
from email.message import EmailMessage
from email.utils import format_datetime, getaddresses, make_msgid, parseaddr, parsedate_to_datetime
from mimetypes import guess_type
from pathlib import Path
from typing import Any, Protocol

from bs4 import BeautifulSoup
from pydantic import BaseModel, Field, field_validator

from ..core.errors import NotConfigured, NotFound, TransientError, ValidationFailed
from ..documents.extraction import summarise_text
from ..documents.values import EMAIL, find_dates
from ..security.isolation import find_embedded_instructions


class Message(BaseModel):
    id: str
    subject: str = ""
    sender: str = ""
    sender_name: str = ""
    to: list[str] = Field(default_factory=list)
    cc: list[str] = Field(default_factory=list)
    date: datetime
    body: str = ""
    attachments: list[str] = Field(default_factory=list)
    message_id: str = ""
    in_reply_to: str = ""
    references: list[str] = Field(default_factory=list)
    folder: str = "INBOX"
    unread: bool = True


class Draft(BaseModel):
    to: list[str]
    subject: str
    body: str
    cc: list[str] = Field(default_factory=list)
    bcc: list[str] = Field(default_factory=list)
    attachments: list[str] = Field(default_factory=list)
    in_reply_to: str = ""
    references: list[str] = Field(default_factory=list)

    @field_validator("to", "cc", "bcc")
    @classmethod
    def _addresses(cls, value: list[str]) -> list[str]:
        for item in value:
            if not EMAIL.fullmatch(parseaddr(item)[1]) or "\n" in item or "\r" in item:
                raise ValueError(f"'{item}' is not a valid email address")
        return value

    @field_validator("subject")
    @classmethod
    def _single_line(cls, value: str) -> str:
        return re.sub(r"[\r\n]+", " ", value).strip()


def _from_mime(raw: Any, ident: str, folder: str = "INBOX", unread: bool = True) -> Message:
    body = ""
    part = raw.get_body(preferencelist=("plain", "html")) if hasattr(raw, "get_body") else None
    if part is not None:
        try:
            body = part.get_content()
        except (LookupError, UnicodeDecodeError):
            body = (part.get_payload(decode=True) or b"").decode("utf-8", "replace")
        if part.get_content_type() == "text/html":
            soup = BeautifulSoup(body, "html.parser")
            for tag in soup(["script", "style"]):
                tag.decompose()
            body = soup.get_text("\n")
    name, sender = parseaddr(str(raw.get("From", "")))
    try:
        when = parsedate_to_datetime(str(raw.get("Date")))
        when = when.replace(tzinfo=UTC) if when.tzinfo is None else when
    except (TypeError, ValueError):
        when = datetime.now(UTC)
    return Message(
        id=ident,
        subject=str(raw.get("Subject", "")),
        sender=sender,
        sender_name=name,
        to=[a for _, a in getaddresses(raw.get_all("To", []))],
        cc=[a for _, a in getaddresses(raw.get_all("Cc", []))],
        date=when,
        body=body.strip(),
        attachments=[p.get_filename() or "attachment" for p in raw.iter_attachments()] if hasattr(raw, "iter_attachments") else [],
        message_id=str(raw.get("Message-ID", "")).strip(),
        in_reply_to=str(raw.get("In-Reply-To", "")).strip(),
        references=str(raw.get("References", "")).split(),
        folder=folder,
        unread=unread,
    )  # fmt: skip


def parse_eml(path: Path) -> Message:
    return _from_mime(message_from_bytes(path.read_bytes(), policy=policy.default), path.name)


def build_mime(draft: Draft, sender: str) -> EmailMessage:
    if not draft.to:
        raise ValidationFailed("the message has no recipient")
    mime = EmailMessage()
    mime["From"], mime["To"], mime["Subject"] = sender, ", ".join(draft.to), draft.subject
    if draft.cc:
        mime["Cc"] = ", ".join(draft.cc)
    mime["Date"], mime["Message-ID"] = format_datetime(datetime.now(UTC)), make_msgid(domain="genii.local")
    if draft.in_reply_to:
        mime["In-Reply-To"] = draft.in_reply_to
        mime["References"] = " ".join([*draft.references, draft.in_reply_to])
    mime.set_content(draft.body)
    for item in draft.attachments:
        path = Path(item)
        main, _, sub = (guess_type(path.name)[0] or "application/octet-stream").partition("/")
        mime.add_attachment(path.read_bytes(), maintype=main, subtype=sub, filename=path.name)
    return mime


class SearchQuery(BaseModel):
    text: str = ""
    sender: str = ""
    subject: str = ""
    since: date | None = None
    until: date | None = None
    unread_only: bool = False
    folder: str = "INBOX"
    limit: int = 100

    def matches(self, m: Message) -> bool:
        haystack = f"{m.subject}\n{m.body}\n{m.sender} {m.sender_name}".lower()
        return (
            all(word in haystack for word in self.text.lower().split())
            and self.sender.lower() in f"{m.sender_name} {m.sender}".lower()
            and self.subject.lower() in m.subject.lower()
            and (self.since is None or m.date.date() >= self.since)
            and (self.until is None or m.date.date() <= self.until)
            and (not self.unread_only or m.unread)
        )


class MailProvider(Protocol):
    name: str
    address: str

    def search(self, query: SearchQuery) -> list[Message]: ...
    def save_draft(self, draft: Draft) -> str: ...
    def send(self, draft: Draft) -> str: ...
    def move(self, message_id: str, folder: str) -> None: ...


class MaildirProvider:
    """A local mailbox directory. Used for offline work, the demonstrations and tests. It cannot send."""

    name = "maildir"

    def __init__(self, path: Path, address: str) -> None:
        self.address = address
        self._box = mailbox.Maildir(path, factory=None, create=True)

    def _folder(self, name: str) -> mailbox.Maildir:
        if name.upper() == "INBOX":
            return self._box
        return self._box.get_folder(name) if name in self._box.list_folders() else self._box.add_folder(name)

    def add(self, mime: EmailMessage, folder: str = "INBOX") -> str:
        return str(self._folder(folder).add(mime.as_bytes()))

    def search(self, query: SearchQuery) -> list[Message]:
        box, out = self._folder(query.folder), []
        for key in box.keys():
            raw = message_from_bytes(box.get_bytes(key), policy=policy.default)
            m = _from_mime(raw, key, query.folder, unread="S" not in box.get_message(key).get_flags())
            if query.matches(m):
                out.append(m)
        return sorted(out, key=lambda m: m.date, reverse=True)[: query.limit]

    def save_draft(self, draft: Draft) -> str:
        return self.add(build_mime(draft, self.address), "Drafts")

    def send(self, draft: Draft) -> str:
        raise NotConfigured("this mailbox is a local folder and cannot send; connect an SMTP or provider account")

    def move(self, message_id: str, folder: str) -> None:
        for name in ["INBOX", *self._box.list_folders()]:
            box = self._folder(name)
            if message_id in box:
                self._folder(folder).add(box.get_message(message_id))
                box.remove(message_id)
                return
        raise NotFound(f"no message {message_id}")


class ImapSmtpProvider:
    """Any standards-based mail account: IMAP for reading and drafts, SMTP for sending."""

    name = "imap_smtp"

    def __init__(
        self, *, address: str, username: str = "", password: str = "", imap_host: str = "", imap_port: int = 993,
        smtp_host: str = "", smtp_port: int = 587, smtp_security: str = "starttls", drafts_folder: str = "Drafts",
    ) -> None:  # fmt: skip
        self.address, self._user, self._password = address, username or address, password
        self._imap, self._smtp = (imap_host, imap_port), (smtp_host, smtp_port)
        self._security, self._drafts = smtp_security, drafts_folder

    def _open(self) -> imaplib.IMAP4_SSL:
        if not self._imap[0]:
            raise NotConfigured("no IMAP server is configured for this account")
        try:
            conn = imaplib.IMAP4_SSL(*self._imap, ssl_context=ssl.create_default_context(), timeout=30)
        except (OSError, imaplib.IMAP4.error) as exc:
            raise TransientError(f"could not reach {self._imap[0]}: {exc}") from exc
        try:
            conn.login(self._user, self._password)
            return conn
        except (OSError, imaplib.IMAP4.abort) as exc:
            raise TransientError(f"{self._imap[0]} closed the connection: {exc}") from exc
        except imaplib.IMAP4.error as exc:
            conn.shutdown()
            if "UNAVAILABLE" in str(exc):
                raise TransientError(f"{self._imap[0]} cannot check the sign-in at the moment") from exc
            raise NotConfigured(f"{self._imap[0]} refused the sign-in for {self._user}") from exc

    @staticmethod
    def _select(conn: imaplib.IMAP4, folder: str, *, readonly: bool) -> None:
        if conn.select(_folder(folder), readonly=readonly)[0] != "OK":
            raise NotFound(f"no folder '{folder}'")

    def search(self, query: SearchQuery) -> list[Message]:
        conn = self._open()
        try:
            self._select(conn, query.folder, readonly=True)
            criteria = ["UNSEEN"] if query.unread_only else ["ALL"]
            if query.since:
                criteria += ["SINCE", query.since.strftime("%d-%b-%Y")]
            for key, words in (("FROM", query.sender), ("SUBJECT", query.subject)):
                if words and words.isascii():  # the rest is compared below; not every server searches it
                    criteria += [key, _quote(words)]
            _, data = conn.uid("SEARCH", *criteria)
            out = []
            for uid in reversed((data[0] or b"").split()):
                _, parts = conn.uid("FETCH", uid.decode(), "(BODY.PEEK[] FLAGS)")
                body = next((p[1] for p in parts if isinstance(p, tuple)), None)
                if body is None:
                    continue
                seen = any(b"\\Seen" in (p[0] if isinstance(p, tuple) else p) for p in parts if p)
                m = _from_mime(message_from_bytes(body, policy=policy.default), uid.decode(), query.folder, not seen)
                if query.matches(m):
                    out.append(m)
                if len(out) >= query.limit:
                    break
            return out
        finally:
            conn.logout()

    def save_draft(self, draft: Draft) -> str:
        mime = build_mime(draft, self.address)
        conn = self._open()
        try:
            status, detail = conn.append(
                _folder(self._drafts), r"(\Draft)", imaplib.Time2Internaldate(time.time()), mime.as_bytes()
            )
            if status != "OK":
                raise ValidationFailed(f"the server refused the draft: {detail[0]!r}")
            return str(mime["Message-ID"])
        finally:
            conn.logout()

    def send(self, draft: Draft) -> str:
        if not self._smtp[0]:
            raise NotConfigured("no SMTP server is configured for this account")
        mime = build_mime(draft, self.address)
        cls = smtplib.SMTP_SSL if self._security == "ssl" else smtplib.SMTP
        try:
            conn = cls(*self._smtp, timeout=30)
        except OSError as exc:  # nothing has been handed over yet, so a retry is safe
            raise TransientError(f"could not reach {self._smtp[0]}: {exc}") from exc
        with conn:
            if self._security == "starttls":
                conn.starttls(context=ssl.create_default_context())
            if self._password:
                conn.login(self._user, self._password)
            refused = conn.send_message(mime, from_addr=self.address, to_addrs=[*draft.to, *draft.cc, *draft.bcc])
        if refused:
            raise ValidationFailed(f"the server refused some recipients: {', '.join(refused)}")
        return str(mime["Message-ID"])

    def move(self, message_id: str, folder: str) -> None:
        conn = self._open()
        try:
            self._select(conn, "INBOX", readonly=False)
            if conn.uid("COPY", message_id, _folder(folder))[0] != "OK":
                raise NotFound(f"no folder '{folder}'")
            conn.uid("STORE", message_id, "+FLAGS", r"(\Deleted)")
            if "UIDPLUS" in str(conn.capability()[1]).upper():  # a plain EXPUNGE also removes what others marked
                conn.uid("EXPUNGE", message_id)
        finally:
            conn.logout()


def _quote(text: str) -> str:
    return '"' + re.sub(r'[\r\n"\\]', "", text) + '"'


def _folder(name: str) -> str:
    """A folder name as IMAP writes it: anything but plain ASCII in modified UTF-7 (RFC 3501, 5.1.3)."""

    def encode(m: re.Match[str]) -> str:
        return "&" + b64encode(m[0].encode("utf-16-be")).decode().rstrip("=").replace("/", ",") + "-"

    return _quote(re.sub(r"[^\x20-\x7e]+", encode, name.replace("&", "&-")))


# --- understanding messages ----------------------------------------------------------------------

_CATEGORIES: dict[str, str] = {
    "finance": r"\b(invoice|payment|remittance|statement|purchase order|quote|quotation|overdue|refund|expenses?)\b",
    "meeting": r"\b(meeting|calendar|agenda|schedule a call|reschedule|availability|invite)\b",
    "support": r"\b(issue|problem|error|not working|complaint|urgent help|ticket|bug|fault)\b",
    "sales": r"\b(proposal|pricing|demo|interested in|new business|tender|rfp)\b",
    "hr": r"\b(leave|holiday request|payroll|interview|candidate|onboarding|contract of employment)\b",
    "newsletter": r"\b(unsubscribe|newsletter|view in browser|webinar)\b",
}
_ACTION = re.compile(
    r"\b(please|could you|can you|would you|kindly|need(?:s)? to|must|make sure|ensure|let me know|send (?:me|us|over)|"
    r"confirm|action required|deadline|by (?:monday|tuesday|wednesday|thursday|friday|end of|cob|close))\b", re.I)  # fmt: skip
_URGENT = re.compile(r"\b(urgent|asap|immediately|final (?:notice|reminder)|today|overdue)\b", re.I)
_WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


class EmailTask(BaseModel):
    text: str
    due: date | None = None


class Triage(BaseModel):
    message_id: str
    subject: str
    sender: str
    category: str
    needs_reply: bool
    urgent: bool
    tasks: list[EmailTask]
    deadlines: list[date]
    summary: str
    warnings: list[str] = Field(default_factory=list)


def _due(text: str, reference: date) -> date | None:
    if dates := find_dates(text):
        return dates[0].value
    low = text.lower()
    if re.search(r"\b(today|end of (the )?day|eod|cob|close of business)\b", low):
        return reference
    if "tomorrow" in low:
        return reference + timedelta(days=1)
    if m := re.search(r"\b(?:by|on|before|this|next)\s+(" + "|".join(_WEEKDAYS) + r")\b", low):
        ahead = (_WEEKDAYS.index(m[1]) - reference.weekday()) % 7 or 7
        return reference + timedelta(days=ahead + (7 if f"next {m[1]}" in low and ahead < 3 else 0))
    if "end of the week" in low or "end of week" in low:
        return reference + timedelta(days=(4 - reference.weekday()) % 7)
    if m := re.search(r"\bwithin (\d{1,2}) (?:working |business )?days\b", low):
        return reference + timedelta(days=int(m[1]))
    return None


def own_text(body: str) -> str:
    """The new part of a message, without quoted history or signature."""
    lines = []
    for line in body.splitlines():
        if re.match(r"^\s*(>|On .{5,80} wrote:|-{2,}\s*Original Message|From:\s)", line) or line.strip() == "--":
            break
        lines.append(line)
    return "\n".join(lines).strip()


def triage(m: Message, own_address: str) -> Triage:
    text = own_text(m.body)
    scores = Counter({k: len(re.findall(p, f"{m.subject} {m.subject} {text}", re.I)) for k, p in _CATEGORIES.items()})
    category, hits = scores.most_common(1)[0]
    if scores["newsletter"]:
        category, hits = "newsletter", 1
    automated = bool(re.search(r"no-?reply|do-?not-?reply|mailer-daemon|notifications?@", m.sender, re.I))
    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text) if s.strip()]
    asks = [s for s in sentences if (s.endswith("?") or _ACTION.search(s)) and 3 <= len(s.split()) <= 60]
    reference = m.date.date()
    tasks = [EmailTask(text=s, due=_due(s, reference)) for s in asks][:8] if category != "newsletter" else []
    addressed = not m.to or own_address.lower() in [a.lower() for a in m.to]
    return Triage(
        message_id=m.id,
        subject=m.subject,
        sender=m.sender,
        category=category if hits else "general",
        needs_reply=bool(asks) and addressed and not automated and category != "newsletter",
        urgent=bool(_URGENT.search(f"{m.subject} {text}")),
        tasks=tasks,
        deadlines=sorted({t.due for t in tasks if t.due}),
        summary=summarise_text(text, 2),
        warnings=[f'text addressed to an automated reader: "{e}"' for e in find_embedded_instructions(m.body)],
    )


def conversations(messages: list[Message]) -> list[list[Message]]:
    """Group into threads by reply headers, then by normalised subject."""
    by_id = {m.message_id: m for m in messages if m.message_id}
    root: dict[str, str] = {}

    def find(m: Message) -> str:
        for ref in [*m.references, m.in_reply_to]:
            if ref in by_id and ref != m.message_id:
                return root.get(ref) or ref
        return m.references[0] if m.references else m.message_id or m.id

    groups: dict[str, list[Message]] = {}
    subjects: dict[str, str] = {}
    for m in sorted(messages, key=lambda x: x.date):
        key = find(m)
        subject = re.sub(r"^((re|fw|fwd|aw)\s*:\s*)+", "", m.subject, flags=re.I).strip().lower()
        if key == m.message_id and re.match(r"^(re|fw|fwd|aw)\s*:", m.subject, re.I) and subject in subjects:
            key = subjects[subject]
        subjects.setdefault(subject, key)
        root[m.message_id] = key
        groups.setdefault(key, []).append(m)
    return sorted(groups.values(), key=lambda g: g[-1].date, reverse=True)


def reply_skeleton(m: Message, t: Triage, signature: str) -> Draft:
    """A draft that acknowledges each request and leaves the answers to a person. It asserts no facts."""
    name = (m.sender_name.split() or [""])[0].strip(",") or "there"
    lines = [f"Hello {name},", "", f'Thank you for your message about "{m.subject.strip()}".']
    if t.tasks:
        lines += ["", "On the points you raised:"]
        for task in t.tasks:
            due = f" (by {task.due:%d %B %Y})" if task.due else ""
            lines.append(f"- {task.text.rstrip('.?!')}{due}: [your answer]")
    lines += ["", "Kind regards,", signature]
    subject = m.subject if re.match(r"^re:", m.subject, re.I) else f"Re: {m.subject}"
    return Draft(
        to=[m.sender], subject=subject, body="\n".join(lines), in_reply_to=m.message_id, references=m.references
    )


def draft_digest(draft: Draft) -> str:
    """Hash of everything that would be sent, attachments included."""
    h = hashlib.sha256(draft.model_dump_json(exclude={"attachments"}).encode())
    for item in draft.attachments:
        h.update(Path(item).name.encode())
        h.update(Path(item).read_bytes())
    return h.hexdigest()
