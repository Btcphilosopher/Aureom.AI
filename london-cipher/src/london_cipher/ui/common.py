"""Shared widgets, background task runner, passphrase broker, clipboard
guard and result renderers."""

from __future__ import annotations

import threading
import traceback
from pathlib import Path
from typing import Any, Callable

from PySide6.QtCore import QObject, QRunnable, Qt, QThreadPool, QTimer, QUrl, Signal, Slot
from PySide6.QtGui import QDesktopServices, QGuiApplication
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ..core.errors import LCError
from ..core.isolation import Callbacks
from ..core.models import (
    IDENTITY_TEXT,
    SIG_STATUS_TEXT,
    DecryptionReport,
    EncryptionReport,
    IdentityState,
    PassphraseRequest,
    SignatureReport,
    SignReport,
    SigStatus,
    VerificationReport,
    fmt_fingerprint,
    fmt_time,
)
from ..core.redact import redact, redact_for_display
from . import theme


# --------------------------------------------------------------------------
# Small widgets
# --------------------------------------------------------------------------

def label(text: str, name: str | None = None, wrap: bool = True, selectable: bool = False) -> QLabel:
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(wrap)
    if selectable:
        lab.setTextInteractionFlags(Qt.TextSelectableByMouse)
    lab.setTextFormat(Qt.PlainText)  # never interpret untrusted text as rich text
    return lab


def section(text: str) -> QLabel:
    return label(text.upper(), "Section", wrap=False)


def brass_rule() -> QFrame:
    f = QFrame()
    f.setObjectName("BrassRule")
    return f


def card(layout) -> QFrame:
    f = QFrame()
    f.setObjectName("Card")
    f.setLayout(layout)
    return f


def primary_button(text: str) -> QPushButton:
    b = QPushButton(text)
    b.setObjectName("Primary")
    return b


def fingerprint_label(fpr: str | None) -> QLabel:
    lab = label(fmt_fingerprint(fpr), "Fingerprint", wrap=True, selectable=True)
    lab.setToolTip("Full fingerprint. Compare all 40 (or 64) characters through an independent channel.")
    return lab


class StatusRow(QWidget):
    """[glyph] TITLE: WORD - detail.  Colour is supplementary."""

    def __init__(self, title: str, kind: str, word: str, detail: str = ""):
        super().__init__()
        glyph, colour = theme.STATUS_STYLE.get(kind, theme.STATUS_STYLE["neutral"])
        lay = QHBoxLayout(self)
        lay.setContentsMargins(4, 3, 4, 3)
        g = QLabel(glyph)
        g.setStyleSheet(f"color: {colour}; font-size: 15px;")
        g.setFixedWidth(22)
        g.setAccessibleName(word)
        t = label(title, wrap=False)
        t.setStyleSheet(f"color: {theme.IVORY_DIM};")
        t.setMinimumWidth(190)
        w = label(word, wrap=False)
        w.setStyleSheet(f"color: {colour}; font-weight: bold;")
        w.setMinimumWidth(150)
        d = label(detail, selectable=True)
        d.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Preferred)
        lay.addWidget(g, 0, Qt.AlignTop)
        lay.addWidget(t, 0, Qt.AlignTop)
        lay.addWidget(w, 0, Qt.AlignTop)
        lay.addWidget(d, 1)
        self.kind, self.word, self.title_text, self.detail_text = kind, word, title, detail

    def text(self) -> str:
        return f"{self.title_text}: {self.word} {self.detail_text}".strip()


class ResultPanel(QFrame):
    """A card holding a heading and StatusRows; can be cleared and refilled."""

    def __init__(self, heading: str = "Result"):
        super().__init__()
        self.setObjectName("Card")
        self.lay = QVBoxLayout(self)
        self.lay.setSpacing(2)
        self.heading = section(heading)
        self.lay.addWidget(self.heading)
        self.rows: list[QWidget] = []
        self.setVisible(False)

    def clear(self):
        for w in self.rows:
            self.lay.removeWidget(w)
            w.deleteLater()
        self.rows = []

    def add(self, widget: QWidget):
        self.lay.addWidget(widget)
        self.rows.append(widget)
        self.setVisible(True)

    def add_row(self, title, kind, word, detail=""):
        self.add(StatusRow(title, kind, word, detail))

    def add_text(self, text: str, name: str | None = "Muted"):
        self.add(label(text, name, selectable=True))

    def add_rule(self):
        self.add(brass_rule())

    def as_text(self) -> str:
        return "\n".join(r.text() if isinstance(r, StatusRow) else (r.text() if isinstance(r, QLabel) else "")
                         for r in self.rows)


class DropZone(QFrame):
    files_dropped = Signal(list)

    def __init__(self, text: str = "Drop files here"):
        super().__init__()
        self.setObjectName("DropZone")
        self.setAcceptDrops(True)
        self.setMinimumHeight(170)
        lay = QVBoxLayout(self)
        lay.setAlignment(Qt.AlignCenter)
        big = label("⇩", wrap=False)
        big.setAlignment(Qt.AlignCenter)
        big.setStyleSheet(f"font-size: 34px; color: {theme.BRASS};")
        t = label(text, wrap=True)
        t.setAlignment(Qt.AlignCenter)
        t.setStyleSheet("font-size: 16px;")
        sub = label("Files are never opened, uploaded or modified. You choose the action next.", "Muted")
        sub.setAlignment(Qt.AlignCenter)
        lay.addWidget(big)
        lay.addWidget(t)
        lay.addWidget(sub)

    def _set_active(self, on: bool):
        self.setProperty("active", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()
            self._set_active(True)

    def dragLeaveEvent(self, e):
        self._set_active(False)

    def dropEvent(self, e):
        self._set_active(False)
        paths = [u.toLocalFile() for u in e.mimeData().urls() if u.isLocalFile()]
        if paths:
            self.files_dropped.emit(paths)


class ProgressStrip(QWidget):
    cancel_requested = Signal()

    def __init__(self):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.text = label("", "Muted", wrap=False)
        self.bar = QProgressBar()
        self.bar.setMinimumWidth(260)
        self.cancel = QPushButton("Cancel")
        self.cancel.clicked.connect(self.cancel_requested.emit)
        lay.addWidget(self.text, 1)
        lay.addWidget(self.bar, 2)
        lay.addWidget(self.cancel)
        self.setVisible(False)

    def start(self, text: str):
        self.text.setText(text)
        self.bar.setRange(0, 0)  # indeterminate until real progress arrives
        self.cancel.setEnabled(True)
        self.setVisible(True)

    def update_progress(self, done: int, total: int | None, phase: str):
        if total:
            self.bar.setRange(0, 1000)
            self.bar.setValue(int(1000 * min(done, total) / total))
            self.bar.setFormat(f"{phase}: {done / 2**20:.1f} / {total / 2**20:.1f} MiB  (%p%)")
        else:
            self.bar.setRange(0, 0)
            self.text.setText(f"{phase}…")

    def stop(self):
        self.setVisible(False)


# --------------------------------------------------------------------------
# Background tasks
# --------------------------------------------------------------------------

class _TaskSignals(QObject):
    progress = Signal(object, object, str)
    finished = Signal(object)
    failed = Signal(object)


class Task(QRunnable):
    """Runs ``fn(callbacks)`` on the thread pool.  ``callbacks`` carries the
    progress sink, the passphrase broker and the cancel event."""

    def __init__(self, fn: Callable[[Callbacks], Any], broker: "PassphraseBroker | None" = None):
        super().__init__()
        self.fn = fn
        self.signals = _TaskSignals()
        self.cancel_event = threading.Event()
        self.broker = broker
        self.setAutoDelete(False)

    def callbacks(self) -> Callbacks:
        return Callbacks(progress=lambda d, t, p: self.signals.progress.emit(d, t, p),
                         passphrase=self.broker.ask if self.broker else None,
                         cancel_event=self.cancel_event)

    def run(self):
        try:
            result = self.fn(self.callbacks())
        except BaseException as e:  # delivered to the GUI thread as a value
            if not isinstance(e, LCError):
                e = LCError("Unexpected error.", diagnostic=redact(traceback.format_exc()))
            self.signals.failed.emit(e)
        else:
            self.signals.finished.emit(result)


_ACTIVE: set[Task] = set()


def start_task(task: Task, on_done: Callable[[Any], None], on_error: Callable[[LCError], None],
               progress: ProgressStrip | None = None, label_text: str = "Working") -> Task:
    _ACTIVE.add(task)

    def finish(fn, value):
        _ACTIVE.discard(task)
        if progress:
            progress.stop()
            try:
                progress.cancel_requested.disconnect(task.cancel_event.set)
            except (RuntimeError, TypeError):
                pass
        fn(value)

    task.signals.finished.connect(lambda r: finish(on_done, r))
    task.signals.failed.connect(lambda e: finish(on_error, e))
    if progress:
        progress.start(label_text)
        progress.cancel_requested.connect(task.cancel_event.set)
        task.signals.progress.connect(progress.update_progress)
    QThreadPool.globalInstance().start(task)
    return task


# --------------------------------------------------------------------------
# Passphrase broker (loopback mode)
# --------------------------------------------------------------------------

class PassphraseDialog(QDialog):
    def __init__(self, req: PassphraseRequest, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Passphrase required")
        self.setModal(True)
        lay = QVBoxLayout(self)
        lay.addWidget(label("GnuPG needs a passphrase to continue.", wrap=True))
        hint = req.uid_hint.strip()
        if hint:
            parts = hint.split(" ", 1)
            lay.addWidget(label(f"Key: {parts[1] if len(parts) > 1 else hint}", selectable=True))
            lay.addWidget(label(f"Key ID shown by GnuPG: {parts[0]}", "Muted", selectable=True))
        else:
            lay.addWidget(label("Passphrase for passphrase-protected (symmetric) data.", "Muted"))
        if req.previous_was_bad:
            w = label("⚠ The previous passphrase was not accepted.")
            w.setStyleSheet(f"color: {theme.WARN};")
            lay.addWidget(w)
        self.edit = QLineEdit()
        self.edit.setEchoMode(QLineEdit.Password)
        lay.addWidget(self.edit)
        lay.addWidget(label("The passphrase is passed directly to GnuPG (loopback mode) and is never stored "
                            "or logged by London Cipher.", "Muted"))
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)


class PassphraseBroker(QObject):
    """Lets a worker thread ask the GUI thread for a passphrase and wait."""

    _ask = Signal(object, object)

    def __init__(self, parent_widget: QWidget | None = None):
        super().__init__()
        self.parent_widget = parent_widget
        self.provider: Callable[[PassphraseRequest], str | None] | None = None  # e.g. demo / tests
        self._ask.connect(self._on_ask, Qt.BlockingQueuedConnection)

    def ask(self, req: PassphraseRequest) -> str | None:
        if self.provider is not None:
            return self.provider(req)
        box: dict = {}
        if threading.current_thread() is threading.main_thread():
            self._on_ask(req, box)
        else:
            self._ask.emit(req, box)
        return box.get("value")

    @Slot(object, object)
    def _on_ask(self, req, box):
        dlg = PassphraseDialog(req, self.parent_widget)
        if dlg.exec() == QDialog.Accepted:
            box["value"] = dlg.edit.text()
        dlg.edit.clear()
        dlg.deleteLater()


# --------------------------------------------------------------------------
# Clipboard
# --------------------------------------------------------------------------

class ClipboardGuard(QObject):
    """Explicit copy with optional timed clearing.  Clipboard managers and
    remote-desktop tools may keep their own copies; clearing cannot reach those."""

    message = Signal(str)

    def __init__(self, seconds_getter: Callable[[], int]):
        super().__init__()
        self.seconds_getter = seconds_getter
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._clear)
        self._copied = None

    def copy(self, text: str, what: str = "Text"):
        QGuiApplication.clipboard().setText(text)
        self._copied = text
        secs = int(self.seconds_getter() or 0)
        if secs > 0:
            self._timer.start(secs * 1000)
            self.message.emit(f"{what} copied. The clipboard will be cleared in {secs} s "
                              "(clipboard managers may keep their own copy).")
        else:
            self.message.emit(f"{what} copied. Automatic clipboard clearing is off.")

    def _clear(self):
        cb = QGuiApplication.clipboard()
        if self._copied is not None and cb.text() == self._copied:
            cb.clear()
            self.message.emit("Clipboard cleared.")
        self._copied = None


# --------------------------------------------------------------------------
# Result rendering
# --------------------------------------------------------------------------

def identity_kind(state: IdentityState) -> str:
    return {IdentityState.FINGERPRINT_CHECKED: "ok", IdentityState.LOCALLY_APPROVED: "ok",
            IdentityState.UNVERIFIED: "warn", IdentityState.REVOKED: "bad", IdentityState.EXPIRED: "bad",
            IdentityState.UNKNOWN_KEY: "warn", IdentityState.OWN_KEY: "ok"}[state]


IDENTITY_WORD = {IdentityState.FINGERPRINT_CHECKED: "FINGERPRINT CHECKED", IdentityState.LOCALLY_APPROVED: "LOCALLY APPROVED",
                 IdentityState.UNVERIFIED: "UNVERIFIED", IdentityState.REVOKED: "REVOKED", IdentityState.EXPIRED: "EXPIRED",
                 IdentityState.UNKNOWN_KEY: "UNKNOWN KEY", IdentityState.OWN_KEY: "YOUR OWN KEY"}

SIG_WORD = {SigStatus.VALID: "VALID", SigStatus.INVALID: "INVALID", SigStatus.MISSING_KEY: "PUBLIC KEY MISSING",
            SigStatus.UNSUPPORTED_ALGORITHM: "UNSUPPORTED ALGORITHM", SigStatus.EXPIRED_KEY: "KEY EXPIRED",
            SigStatus.REVOKED_KEY: "KEY REVOKED", SigStatus.EXPIRED_SIGNATURE: "SIGNATURE EXPIRED",
            SigStatus.INCOMPLETE: "INCOMPLETE"}
SIG_KIND = {SigStatus.VALID: "ok", SigStatus.INVALID: "bad", SigStatus.MISSING_KEY: "warn",
            SigStatus.UNSUPPORTED_ALGORITHM: "warn", SigStatus.EXPIRED_KEY: "warn", SigStatus.REVOKED_KEY: "bad",
            SigStatus.EXPIRED_SIGNATURE: "warn", SigStatus.INCOMPLETE: "warn"}


def render_signature(panel: ResultPanel, s: SignatureReport, index: int | None = None) -> None:
    pre = f"Signature {index}: " if index is not None else ""
    panel.add_row(pre + "Cryptographic validity", SIG_KIND[s.status], SIG_WORD[s.status], SIG_STATUS_TEXT[s.status])
    panel.add_row("Signer identity (your label)", identity_kind(s.identity_state), IDENTITY_WORD[s.identity_state],
                  IDENTITY_TEXT[s.identity_state] + (f" — {s.identity_note}" if s.identity_note else ""))
    if s.primary_fingerprint:
        panel.add_row("Signer primary key", "info", "", fmt_fingerprint(s.primary_fingerprint))
    panel.add_row("Signing (sub)key" if s.primary_fingerprint else "Key reported by signature", "info", "",
                  fmt_fingerprint(s.fingerprint) if len(s.fingerprint) >= 40 else
                  f"{s.fingerprint} (key ID only - not sufficient to identify a key)")
    if s.claimed_identity:
        panel.add_row("Claimed identity on key", "neutral", "", s.claimed_identity + "  (a claim, not proof of identity)")
    panel.add_row("Signature time", "neutral", "", fmt_time(s.created) + (f"; expires {fmt_time(s.expires)}" if s.expires else ""))
    key_state = "revoked" if s.key_revoked else "expired" if s.key_expired else "usable" if s.primary_fingerprint else "unknown"
    panel.add_row("Signing key status", "bad" if key_state == "revoked" else "warn" if key_state in ("expired", "unknown") else "ok",
                  key_state.upper(), "")
    panel.add_row("GnuPG web-of-trust validity", "neutral", s.gnupg_validity.upper(),
                  "GnuPG's own trust model (separate from your labels; London Cipher does not change it)")
    panel.add_row("Algorithms / backend status", "neutral", "", f"{s.pubkey_algo}, {s.hash_algo}; {s.backend_status}; "
                  f"summary: {', '.join(s.summary_flags) or 'none'}")


def render_verification(panel: ResultPanel, v: VerificationReport, title: str = "Verification") -> None:
    panel.clear()
    panel.heading.setText(title.upper())
    panel.add_row("Operation", "info", "VERIFY", f"{v.data_name or '(message)'}"
                  + (f" with {v.signature_name}" if v.signature_name else ""))
    if not v.signatures:
        panel.add_row("Signature", "warn", "NONE FOUND", v.note or "No signature present.")
        panel.add_row("Verification", "warn", "INCOMPLETE", "")
    for i, s in enumerate(v.signatures, 1):
        if len(v.signatures) > 1:
            panel.add_rule()
        render_signature(panel, s, i if len(v.signatures) > 1 else None)
    if v.diagnostics.strip():
        panel.add_text("Backend diagnostics (from GnuPG):\n" + redact_for_display(v.diagnostics).strip())


def render_decryption(panel: ResultPanel, r: DecryptionReport) -> None:
    panel.clear()
    panel.heading.setText("DECRYPTION RESULT")
    panel.add_row("Operation", "info", "DECRYPT", r.input_name)
    panel.add_row("Decryption", "ok" if r.decryption_ok else "bad", "SUCCEEDED" if r.decryption_ok else "FAILED",
                  ("passphrase-protected (symmetric)" if r.symmetric else
                   f"with your key {fmt_fingerprint(r.decrypted_with)}") + (f"; cipher {r.cipher}" if r.cipher else ""))
    panel.add_row("Integrity check", "ok" if r.integrity_ok else "bad", "PASSED" if r.integrity_ok else "FAILED", r.integrity_detail)
    for rc in r.recipients:
        who = (f"key ID matches {fmt_fingerprint(rc.known_fingerprint)} ({rc.known_identity}) in this keyring"
               if rc.known_fingerprint else "a key not in this keyring (only its key ID is in the message)")
        panel.add_row("Encrypted to", "neutral", "", f"subkey ID {rc.keyid} [{rc.pubkey_algo}] - {who}; {rc.status}")
    if r.signature_present:
        for i, s in enumerate(r.verification.signatures, 1):
            panel.add_rule()
            panel.add_row("Signature present", "info", "YES", "")
            render_signature(panel, s, i if len(r.verification.signatures) > 1 else None)
    else:
        panel.add_row("Signature present", "neutral", "NO", "The content is not signed; its origin is not authenticated.")
    if r.embedded_filename:
        panel.add_row("Name stored in message", "neutral", "", f"{r.embedded_filename} (sender-supplied; not used for the output name)")
    if r.output_path:
        panel.add_row("Output written", "ok" if r.output_written else "bad", "YES" if r.output_written else "NO",
                      f"{r.output_path} ({r.bytes_written} bytes; private file). Not opened automatically.")
    elif r.plaintext is not None:
        panel.add_row("Output", "ok", "SHOWN AS PLAIN TEXT", f"{r.bytes_written} bytes (no rich-text rendering)")
    if r.looks_like_archive:
        panel.add_row("Archive", "info", "TAR ARCHIVE", "Not extracted. Use 'Inspect and extract archive' to review it first.")
    if r.diagnostics.strip():
        panel.add_text("Backend diagnostics (from GnuPG):\n" + redact_for_display(r.diagnostics).strip())


def render_encryption(panel: ResultPanel, r: EncryptionReport) -> None:
    panel.clear()
    panel.heading.setText("ENCRYPTION RESULT")
    panel.add_row("Operation", "info", "ENCRYPT", f"{r.input_name} ({r.input_bytes} bytes); mode: {r.mode}")
    for rc in r.recipients:
        panel.add_row("Recipient", identity_kind(rc.identity_state), IDENTITY_WORD[rc.identity_state],
                      f"{fmt_fingerprint(rc.fingerprint)}  {rc.identity}  (encryption subkey {rc.encryption_subkey})")
    if r.mode == "passphrase":
        panel.add_row("Recipients", "info", "PASSPHRASE ONLY", "Anyone with the passphrase can decrypt.")
    panel.add_row("Signed", "ok" if r.signed_by else "neutral", "YES" if r.signed_by else "NO",
                  fmt_fingerprint(r.signed_by) if r.signed_by else "")
    if r.mode == "public-key":
        panel.add_row("You can decrypt it", "ok" if r.includes_sender else "warn", "YES" if r.includes_sender else "NO",
                      "" if r.includes_sender else "None of your own keys is a recipient.")
    if r.archive_manifest:
        m = r.archive_manifest
        panel.add_row("Folder archive", "info", "TAR", f"{m['file_count']} files, {m['directory_count']} folders, "
                      f"{m['total_bytes']} bytes; skipped {len(m['skipped'])} link/special entries")
    if r.output_path:
        panel.add_row("Output written", "ok", "YES", f"{r.output_path} ({r.output_bytes} bytes)")
    panel.add_text("Encryption protects the content. It does not hide recipient key IDs, file names and sizes "
                   "outside the message, e-mail headers, or who communicates with whom.")


def render_sign(panel: ResultPanel, r: SignReport) -> None:
    panel.clear()
    panel.heading.setText("SIGNATURE CREATED")
    panel.add_row("Operation", "info", r.mode.upper(), f"{r.input_name} ({r.input_bytes} bytes)")
    panel.add_row("Signer", "ok", "SIGNED", fmt_fingerprint(r.signer_fingerprint))
    panel.add_row("Details", "neutral", "", f"{r.hash_algo}, {fmt_time(r.created)}, {'armoured' if r.armor else 'binary'}")
    if r.output_path:
        panel.add_row("Output written", "ok", "YES", r.output_path)


def show_error(parent, err: Exception, title: str = "Operation failed") -> None:
    if isinstance(err, LCError):
        msg = err.message
        diag = err.diagnostic
    else:
        msg, diag = "Unexpected error.", redact(str(err))
    box = QMessageBox(parent)
    box.setIcon(QMessageBox.Warning)
    box.setWindowTitle(title)
    box.setText(msg)
    if diag:
        box.setDetailedText("Backend diagnostics (redacted):\n" + diag)
    box.exec()


def error_rows(panel: ResultPanel, err: Exception, operation: str, subject: str = "") -> None:
    panel.clear()
    panel.heading.setText(f"{operation.upper()} FAILED")
    code = getattr(err, "code", "error")
    panel.add_row("Operation", "info", operation.upper(), subject)
    panel.add_row("Result", "bad" if code != "cancelled" else "warn", "CANCELLED" if code == "cancelled" else "FAILED",
                  getattr(err, "message", str(err)))
    panel.add_row("Output written", "neutral", "NO", "Nothing was written; temporary data was removed.")
    diag = getattr(err, "diagnostic", None)
    if diag:
        panel.add_text("Backend diagnostics:\n" + diag)


def reveal_in_folder(path: str) -> None:
    """Open the containing folder only - never the decrypted file itself."""
    QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(path).parent)))


class ConfirmDialog(QDialog):
    """Deliberate confirmation: checkbox(es) and optionally a typed phrase."""

    def __init__(self, title: str, message: str, *, checks: list[str] = (), typed: str | None = None,
                 action: str = "Continue", danger: bool = False, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setMinimumWidth(560)
        lay = QVBoxLayout(self)
        lay.addWidget(label(message, selectable=True))
        self.boxes = []
        for c in checks:
            cb = QCheckBox(c)
            cb.toggled.connect(self._update)
            self.boxes.append(cb)
            lay.addWidget(cb)
        self.typed = typed
        self.edit = None
        if typed:
            lay.addWidget(label(f"Type  {typed}  to confirm:"))
            self.edit = QLineEdit()
            self.edit.setObjectName("Fingerprint")
            self.edit.textChanged.connect(self._update)
            lay.addWidget(self.edit)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.ok = QPushButton(action)
        self.ok.setObjectName("Danger" if danger else "Primary")
        bb.addButton(self.ok, QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._update()

    def _update(self):
        ok = all(b.isChecked() for b in self.boxes)
        if self.typed:
            ok = ok and self.edit.text().strip().upper() == self.typed.upper()
        self.ok.setEnabled(ok)
