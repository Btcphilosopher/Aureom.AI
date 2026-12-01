"""Dialogs for key management, review and confirmation flows."""

from __future__ import annotations

import os
import time
from pathlib import Path

from PySide6.QtCore import QDate, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QHeaderView,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core import archive
from ..core.errors import InputRejected, LCError
from ..core.models import (
    IDENTITY_TEXT,
    KEY_PROFILES,
    IdentityState,
    ImportPreview,
    KeyGenSpec,
    KeyInfo,
    fmt_fingerprint,
    fmt_time,
)
from ..core.ops import KEY_IMPORT_LIMIT
from ..core.paths import looks_synchronised
from .common import (
    IDENTITY_WORD,
    ConfirmDialog,
    ProgressStrip,
    ResultPanel,
    Task,
    brass_rule,
    fingerprint_label,
    identity_kind,
    label,
    primary_button,
    section,
    show_error,
    start_task,
)
from .context import AppContext

EXPIRY_CHOICES = [("1 year", 365), ("2 years", 730), ("3 years", 1095), ("5 years", 1826), ("Never expires", 0),
                  ("Custom date…", -1)]


def _expiry_widgets(default_index: int = 1):
    combo = QComboBox()
    for text, _days in EXPIRY_CHOICES:
        combo.addItem(text)
    combo.setCurrentIndex(default_index)
    date = QDateEdit(QDate.currentDate().addYears(2))
    date.setCalendarPopup(True)
    date.setMinimumDate(QDate.currentDate().addDays(1))
    date.setVisible(False)
    combo.currentIndexChanged.connect(lambda i: date.setVisible(EXPIRY_CHOICES[i][1] == -1))

    def seconds() -> int:
        days = EXPIRY_CHOICES[combo.currentIndex()][1]
        if days == -1:
            target = date.date().startOfDay().toSecsSinceEpoch()
            return max(86400, int(target - time.time()))
        return days * 86400
    return combo, date, seconds


# --------------------------------------------------------------------------
# Key generation
# --------------------------------------------------------------------------

class KeyGenDialog(QDialog):
    def __init__(self, ctx: AppContext, parent=None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Generate a new key")
        self.setMinimumWidth(640)
        lay = QVBoxLayout(self)
        form = QFormLayout()
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name shown to people who receive your public key")
        self.email = QLineEdit()
        self.email.setPlaceholderText("Optional, e.g. you@example.org")
        self.comment = QLineEdit()
        self.comment.setPlaceholderText("Optional; becomes part of your public identity")
        self.profile = QComboBox()
        for p in KEY_PROFILES.values():
            self.profile.addItem(p.label, p.id)
        self.profile_desc = label("", "Muted", selectable=True)
        self.profile.currentIndexChanged.connect(self._profile_changed)
        self.expiry, self.expiry_date, self._expiry_seconds = _expiry_widgets()
        exp_row = QHBoxLayout()
        exp_row.addWidget(self.expiry)
        exp_row.addWidget(self.expiry_date)
        form.addRow("Display name", self.name)
        form.addRow("E-mail identifier", self.email)
        form.addRow("Comment", self.comment)
        form.addRow("Key profile", self.profile)
        form.addRow("", self.profile_desc)
        form.addRow("Expiry", exp_row)
        lay.addLayout(form)
        lay.addWidget(label("Structure: a primary key used only to certify, plus a separate signing subkey and a "
                            "separate encryption subkey. Expiry can be extended later while you hold the key.", "Muted"))
        lay.addWidget(brass_rule())
        lay.addWidget(section("Passphrase protection"))
        self.loopback = ctx.service.passphrase_mode == "loopback"
        if self.loopback:
            self.pw1 = QLineEdit()
            self.pw1.setEchoMode(QLineEdit.Password)
            self.pw1.setPlaceholderText("Passphrase")
            self.pw2 = QLineEdit()
            self.pw2.setEchoMode(QLineEdit.Password)
            self.pw2.setPlaceholderText("Repeat passphrase")
            lay.addWidget(self.pw1)
            lay.addWidget(self.pw2)
            lay.addWidget(label("Used once to protect the new secret key inside GnuPG; never stored by London Cipher. "
                                "A long phrase of several unrelated words is easier to remember than a short complex one.",
                                "Muted"))
        else:
            lay.addWidget(label("GnuPG's own passphrase dialog (pinentry) will ask you to choose the passphrase.", "Muted"))
        self.no_pw = QCheckBox("Create the key WITHOUT a passphrase (anyone who copies the key file can use it)")
        lay.addWidget(self.no_pw)
        self.note = label("Nothing is uploaded or published. The key exists only in this keyring until you export it.", "Muted")
        lay.addWidget(self.note)
        self.progress = ProgressStrip()
        self.progress.cancel.setVisible(False)
        lay.addWidget(self.progress)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.go = primary_button("Generate key")
        bb.addButton(self.go, QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self._generate)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.result_key: KeyInfo | None = None
        self._profile_changed()

    def _profile_changed(self):
        p = KEY_PROFILES[self.profile.currentData()]
        self.profile_desc.setText(p.description)

    def _generate(self):
        spec = KeyGenSpec(name=self.name.text(), email=self.email.text(), comment=self.comment.text(),
                          profile=self.profile.currentData(), expires_seconds=self._expiry_seconds(),
                          protect_with_passphrase=not self.no_pw.isChecked())
        try:
            self.ctx.service.keys.validate_spec(spec)
        except LCError as e:
            show_error(self, e, "Check the details")
            return
        pw = None
        if self.no_pw.isChecked():
            d = ConfirmDialog("Unprotected key", "A key without a passphrase can be used by anyone who obtains a copy "
                              "of your keyring or a backup of it.", checks=["I understand and still want no passphrase"],
                              action="Create unprotected key", danger=True, parent=self)
            if d.exec() != QDialog.Accepted:
                return
        elif self.loopback:
            if not self.pw1.text() or self.pw1.text() != self.pw2.text():
                show_error(self, InputRejected("The passphrases are empty or do not match."), "Passphrase")
                return
            if len(self.pw1.text()) < 10:
                d = ConfirmDialog("Short passphrase", "This passphrase is short. Short passphrases can be guessed if "
                                  "the key file is stolen.", checks=["Use it anyway"], parent=self)
                if d.exec() != QDialog.Accepted:
                    return
            pw = self.pw1.text()
        self.pw_value = pw
        if self.loopback:
            self.pw1.clear()
            self.pw2.clear()
        from ..core.backend import LocalChannel
        provider = (lambda req: pw) if pw is not None else None
        task = Task(lambda cb: self.ctx.service.keys.generate(spec, channel=LocalChannel(passphrase=provider)),
                    self.ctx.broker)
        self.go.setEnabled(False)
        start_task(task, self._done, self._failed, self.progress, "Generating key (GnuPG)")

    def _done(self, key: KeyInfo):
        self.result_key = key
        self.pw_value = None
        self.ctx.events.keys_changed.emit()
        self.accept()

    def _failed(self, err):
        self.pw_value = None
        self.go.setEnabled(True)
        show_error(self, err, "Key generation failed")


class KeyCreatedDialog(QDialog):
    """Post-generation guidance: fingerprint, public export, revocation
    certificate and private-key backup."""

    def __init__(self, ctx: AppContext, key: KeyInfo, parent=None):
        super().__init__(parent)
        self.ctx, self.key = ctx, key
        self.setWindowTitle("Key created")
        self.setMinimumWidth(720)
        lay = QVBoxLayout(self)
        lay.addWidget(section("Your new key"))
        lay.addWidget(label(key.primary_uid.uid if key.primary_uid else key.display_name, selectable=True))
        lay.addWidget(label("Full fingerprint (read this to people who need to verify your key):", "Muted"))
        fp = fingerprint_label(key.fingerprint)
        fp.setStyleSheet("font-size: 16px;")
        lay.addWidget(fp)
        table = KeyStructureTable(key)
        lay.addWidget(table)
        lay.addWidget(brass_rule())
        steps = [
            ("1. Share your public key", "Export it and send it to correspondents. They must check the fingerprint "
             "with you through another channel (in person, a phone call you initiated).", "Export public key…",
             self._export_public),
            ("2. Store the revocation certificate", "GnuPG created a revocation certificate. If your key is lost or "
             "compromised, it lets you announce that the key must no longer be used - even without the passphrase. "
             "Anyone holding it can revoke your key, so keep it offline and apart from the secret key.",
             "Save a copy…", self._save_rev),
            ("3. Back up the private key", "Without a backup, losing this computer means losing access to everything "
             "encrypted to this key. The Backup assistant exports a passphrase-protected copy and can test it.",
             "Open backup assistant…", self._backup),
        ]
        for title, text, button, fn in steps:
            row = QHBoxLayout()
            col = QVBoxLayout()
            col.addWidget(label(title))
            col.addWidget(label(text, "Muted"))
            row.addLayout(col, 1)
            b = QPushButton(button)
            b.clicked.connect(fn)
            row.addWidget(b, 0, Qt.AlignTop)
            lay.addLayout(row)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        bb.rejected.connect(self.reject)
        bb.accepted.connect(self.accept)
        lay.addWidget(bb)

    def _export_public(self):
        d = QFileDialog.getExistingDirectory(self, "Folder for the public key")
        if d:
            try:
                p = self.ctx.service.export_public_to([self.key.fingerprint], d)
                self.ctx.events.message.emit(f"Public key exported to {p}")
            except LCError as e:
                show_error(self, e)

    def _save_rev(self):
        save_revocation_copy(self.ctx, self.key, self)

    def _backup(self):
        BackupDialog(self.ctx, self.key, self).exec()


def save_revocation_copy(ctx: AppContext, key: KeyInfo, parent) -> None:
    if ctx.service.keys.revocation_certificate_path(key.fingerprint) is None:
        show_error(parent, InputRejected("GnuPG has no stored revocation certificate for this key in this keyring "
                                         "(it is only created automatically when a key is generated here)."))
        return
    path, _ = QFileDialog.getSaveFileName(parent, "Save revocation certificate", f"{key.fingerprint[-16:]}-revocation.rev")
    if not path:
        return
    try:
        ctx.service.save_revocation_certificate_copy(key.fingerprint, Path(path))
        ctx.events.message.emit("Revocation certificate saved. Keep it offline, separate from your secret key.")
    except LCError as e:
        show_error(parent, e)


class KeyStructureTable(QTableWidget):
    def __init__(self, key: KeyInfo):
        super().__init__(len(key.subkeys), 6)
        self.setHorizontalHeaderLabels(["Role", "Algorithm", "Fingerprint", "Created", "Expires", "Status"])
        self.verticalHeader().setVisible(False)
        self.setEditTriggers(QTableWidget.NoEditTriggers)
        self.setAlternatingRowColors(True)
        for i, s in enumerate(key.subkeys):
            status = "revoked" if s.revoked else "expired" if s.expired else "invalid" if s.invalid else "usable"
            if s.has_secret:
                status += ", secret available"
            day = lambda ts: time.strftime("%Y-%m-%d", time.gmtime(ts))  # noqa: E731
            vals = [s.role, f"{s.algorithm} ({s.length} bits)", fmt_fingerprint(s.fingerprint),
                    day(s.created), day(s.expires) if s.expires else "never", status]
            for j, v in enumerate(vals):
                it = QTableWidgetItem(v)
                if j == 2:
                    f = it.font()
                    f.setFamily("DejaVu Sans Mono")
                    it.setFont(f)
                self.setItem(i, j, it)
        self.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.horizontalHeader().setStretchLastSection(True)
        self.setMinimumHeight(40 + 30 * len(key.subkeys))


# --------------------------------------------------------------------------
# Import
# --------------------------------------------------------------------------

class ImportDialog(QDialog):
    def __init__(self, ctx: AppContext, parent=None, *, initial_file: str | None = None):
        super().__init__(parent)
        self.ctx = ctx
        self.setWindowTitle("Import keys")
        self.setMinimumSize(820, 620)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Select a key file or paste an armoured key block. Nothing is imported until you have "
                            "reviewed the preview and pressed Import.", "Muted"))
        row = QHBoxLayout()
        self.file_btn = QPushButton("Choose file…")
        self.file_btn.clicked.connect(self._choose)
        self.file_lbl = label("", "Muted", wrap=False)
        row.addWidget(self.file_btn)
        row.addWidget(self.file_lbl, 1)
        lay.addLayout(row)
        self.paste = QPlainTextEdit()
        self.paste.setObjectName("Mono")
        self.paste.setPlaceholderText("-----BEGIN PGP PUBLIC KEY BLOCK-----\n…")
        self.paste.setMaximumHeight(140)
        lay.addWidget(self.paste)
        self.preview_btn = QPushButton("Preview")
        self.preview_btn.clicked.connect(self._preview)
        lay.addWidget(self.preview_btn, 0, Qt.AlignLeft)
        self.panel = ResultPanel("Preview")
        scroll = QScrollArea()
        scroll.setObjectName("Scroll")
        scroll.setWidgetResizable(True)
        holder = QWidget()
        holder.setObjectName("ScrollBody")
        hl = QVBoxLayout(holder)
        hl.addWidget(self.panel)
        hl.addStretch(1)
        scroll.setWidget(holder)
        lay.addWidget(scroll, 1)
        self.progress = ProgressStrip()
        lay.addWidget(self.progress)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        self.import_btn = primary_button("Import")
        self.import_btn.setEnabled(False)
        bb.addButton(self.import_btn, QDialogButtonBox.ActionRole)
        self.import_btn.clicked.connect(self._import)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.data: bytes | None = None
        self.preview: ImportPreview | None = None
        if initial_file:
            self._load(initial_file)

    def _choose(self):
        path, _ = QFileDialog.getOpenFileName(self, "Key file", "", "OpenPGP keys (*.asc *.gpg *.pgp *.key);;All files (*)")
        if path:
            self._load(path)

    def _load(self, path: str):
        try:
            size = os.path.getsize(path)
            if size > KEY_IMPORT_LIMIT:
                raise InputRejected(f"The file is larger than the {KEY_IMPORT_LIMIT // 2**20} MiB key import limit.")
            with open(path, "rb") as f:
                self.data = f.read()
        except (OSError, LCError) as e:
            show_error(self, e if isinstance(e, LCError) else InputRejected(str(e)))
            return
        self.file_lbl.setText(f"{Path(path).name} ({size} bytes)")
        self.paste.setPlainText("")
        self._preview()

    def _preview(self):
        if self.paste.toPlainText().strip():
            self.data = self.paste.toPlainText().encode("utf-8")
        if not self.data:
            return
        data = self.data
        self.import_btn.setEnabled(False)
        start_task(Task(lambda cb: self.ctx.service.preview_import(data, callbacks=cb)), self._show_preview,
                   self._preview_failed, self.progress, "Reading key data (nothing is imported)")

    def _preview_failed(self, err):
        self.panel.clear()
        self.panel.add_row("Preview", "bad", "REJECTED", getattr(err, "message", str(err)))
        if getattr(err, "diagnostic", None):
            self.panel.add_text(err.diagnostic)

    def _show_preview(self, pv: ImportPreview):
        self.preview = pv
        p = self.panel
        p.clear()
        p.add_row("Keys found", "info", str(len(pv.keys)), f"{pv.size} bytes of key data")
        p.add_row("Secret key material", "warn" if pv.contains_secret else "neutral",
                  "PRESENT" if pv.contains_secret else "NONE", "")
        for k in pv.keys:
            p.add_rule()
            p.add_row("Fingerprint", "info", "", fmt_fingerprint(k.fingerprint))
            for u in k.uids:
                p.add_row("Claimed identity", "neutral", "REVOKED UID" if u.revoked else "", u.uid + "  (unverified claim)")
            p.add_row("Key type", "neutral", "", ", ".join(f"{s.role}: {s.algorithm}" for s in k.subkeys))
            p.add_row("Expiry", "warn" if k.expired else "neutral", "EXPIRED" if k.expired else "",
                      fmt_time(k.expires) if k.expires else "does not expire")
            p.add_row("Revocation", "bad" if k.revoked else "ok", "REVOKED" if k.revoked else "NOT REVOKED", "")
            p.add_row("Secret key", "warn" if k.has_secret else "neutral", "INCLUDED" if k.has_secret else "NOT INCLUDED", "")
        p.add_rule()
        for w in pv.warnings:
            p.add_row("Warning", "warn", "", w)
        self.import_btn.setEnabled(True)
        self.import_btn.setText(f"Import {len(pv.keys)} key(s)")

    def _import(self):
        if not self.preview or not self.data:
            return
        if self.preview.contains_secret:
            d = ConfirmDialog("Import secret key", "This data contains secret key material. Import it only if it is "
                              "your own key (for example, restoring a backup).",
                              checks=["This is my own key"], action="Import", parent=self)
            if d.exec() != QDialog.Accepted:
                return
        data, fprs = self.data, [k.fingerprint for k in self.preview.keys]
        self.import_btn.setEnabled(False)
        start_task(Task(lambda cb: self.ctx.service.import_keys(data, fprs, callbacks=cb), self.ctx.broker),
                   self._imported, lambda e: show_error(self, e, "Import failed"), self.progress, "Importing")

    def _imported(self, outcome):
        self.ctx.events.keys_changed.emit()
        self.panel.clear()
        self.panel.add_row("Import", "ok", "DONE", f"{outcome.imported} new, {outcome.unchanged} unchanged, "
                           f"{outcome.new_user_ids} new user IDs, {outcome.new_subkeys} new subkeys, "
                           f"{outcome.new_revocations} new revocations, {outcome.secret_imported} secret keys")
        for f in outcome.fingerprints:
            self.panel.add_row("Key", "info", "", fmt_fingerprint(f))
        for pr in outcome.problems:
            self.panel.add_row("Problem", "warn", "", pr)
        self.panel.add_row("Identity", "warn", "UNVERIFIED", "Imported keys are not verified. Check fingerprints in Contacts.")
        self.import_btn.setText("Imported")


# --------------------------------------------------------------------------
# Recipient review (before encryption)
# --------------------------------------------------------------------------

class RecipientReviewDialog(QDialog):
    def __init__(self, ctx: AppContext, recipients: list[str], *, signer: str | None, symmetric: bool,
                 subject: str, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Review before encrypting")
        self.setMinimumSize(860, 520)
        lay = QVBoxLayout(self)
        lay.addWidget(section("You are about to encrypt"))
        lay.addWidget(label(subject, selectable=True))
        self.ok_to_go = True
        need_ack = False
        if symmetric:
            lay.addWidget(label("Mode: passphrase only (symmetric). Anyone who knows the passphrase can decrypt. "
                                "No public keys are used.", selectable=True))
        else:
            reviews = ctx.service.review_recipients(recipients)
            holder = QWidget()
            holder.setObjectName("ScrollBody")
            hl = QVBoxLayout(holder)
            for r in reviews:
                subkey = r.assessment.subkeys[-1] if r.assessment.subkeys else None
                panel = ResultPanel(r.key.primary_uid.uid if r.key.primary_uid else r.key.display_name)
                panel.add_row("Key fingerprint", "info", "", fmt_fingerprint(r.key.fingerprint))
                if subkey:
                    panel.add_row("Encryption subkey used", "info", "", f"{fmt_fingerprint(subkey.fingerprint)}  "
                                  f"({subkey.algorithm}, expires {fmt_time(subkey.expires) if subkey.expires else 'never'})")
                else:
                    panel.add_row("Encryption subkey used", "bad", "NONE", "")
                panel.add_row("Your identity label", identity_kind(r.identity), IDENTITY_WORD[r.identity],
                              IDENTITY_TEXT[r.identity] + (f" \u2014 contact: {', '.join(r.contact_names)}" if r.contact_names else ""))
                panel.add_row("Suitability", "ok" if r.assessment.usable else "bad",
                              "SUITABLE" if r.assessment.usable else "UNSUITABLE", " ".join(r.assessment.reasons))
                for w in r.assessment.warnings:
                    panel.add_row("Warning", "warn", "", w)
                hl.addWidget(panel)
                if not r.assessment.usable:
                    self.ok_to_go = False
                if r.identity not in (IdentityState.FINGERPRINT_CHECKED, IdentityState.LOCALLY_APPROVED,
                                      IdentityState.OWN_KEY):
                    need_ack = True
            hl.addStretch(1)
            scroll = QScrollArea()
            scroll.setObjectName("Scroll")
            scroll.setWidgetResizable(True)
            scroll.setWidget(holder)
            lay.addWidget(scroll, 1)
            own = set(ctx.service.own_fingerprints())
            if not own & set(recipients):
                w = label("⚠ NONE OF YOUR OWN KEYS IS A RECIPIENT: you will not be able to decrypt the result yourself.")
                w.setStyleSheet("color: #DDAA4A; font-weight: bold;")
                lay.addWidget(w)
        if signer:
            lay.addWidget(label(f"Signed with your key {fmt_fingerprint(signer)}", selectable=True))
        lay.addWidget(label("Encryption protects the content only. Recipient key IDs, the size of the data, file "
                            "names outside the message, e-mail headers and traffic patterns remain visible.", "Muted"))
        self.ack = None
        if need_ack:
            self.ack = QCheckBox("I understand that at least one recipient's fingerprint has not been checked.")
            lay.addWidget(self.ack)
            self.ack.toggled.connect(self._update)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.go = primary_button("Encrypt")
        bb.addButton(self.go, QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        if not self.ok_to_go:
            lay.addWidget(label("✖ At least one recipient is unsuitable (see Notes). Encryption is blocked."))
        lay.addWidget(bb)
        self._update()

    def _update(self):
        self.go.setEnabled(self.ok_to_go and (self.ack is None or self.ack.isChecked()))


# --------------------------------------------------------------------------
# Secret export
# --------------------------------------------------------------------------

def export_secret_flow(ctx: AppContext, key: KeyInfo, parent) -> None:
    path, _ = QFileDialog.getSaveFileName(parent, "Destination for the SECRET key export",
                                          f"{key.display_name}-{key.fingerprint[-16:]}-SECRET.asc")
    if not path:
        return
    dest = Path(path)
    sync = looks_synchronised(dest.parent)
    msg = (f"You are exporting the SECRET key\n\n  {fmt_fingerprint(key.fingerprint)}\n  {key.display_name}\n\n"
           f"to\n\n  {dest}\n\nGnuPG will ask for the key's passphrase; the exported file stays protected by it. "
           "Anyone who obtains this file and guesses or learns the passphrase can decrypt your messages and sign as you.")
    if sync:
        msg += ("\n\n⚠ This folder looks like a cloud-synchronised folder. Copies may be kept by the provider "
                "and on other devices, and deleting it later does not reliably remove those copies.")
    checks = ["I chose this destination deliberately"]
    if sync:
        checks.append("I accept that a synchronised folder may keep copies")
    d = ConfirmDialog("Export secret key", msg, checks=checks, typed=key.fingerprint[-8:], action="Export secret key",
                      danger=True, parent=parent)
    if d.exec() != QDialog.Accepted:
        return
    task = Task(lambda cb: ctx.service.export_secret_to(key.fingerprint, dest, confirmed=True, allow_synchronised=sync,
                                                        channel=ctx.channel(cb)), ctx.broker)
    start_task(task, lambda p: ctx.events.message.emit(f"Secret key exported to {p} (mode 0600)."),
               lambda e: show_error(parent, e, "Secret key export failed"))


# --------------------------------------------------------------------------
# Expiry
# --------------------------------------------------------------------------

class ExpiryDialog(QDialog):
    def __init__(self, ctx: AppContext, key: KeyInfo, parent=None):
        super().__init__(parent)
        self.ctx, self.key = ctx, key
        self.setWindowTitle("Change expiry")
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"{key.display_name}\n{fmt_fingerprint(key.fingerprint)}", selectable=True))
        lay.addWidget(label(f"Current expiry: {fmt_time(key.expires) if key.expires else 'never'}", "Muted"))
        self.combo, self.date, self.seconds = _expiry_widgets()
        lay.addWidget(self.combo)
        lay.addWidget(self.date)
        self.scope = QComboBox()
        self.scope.addItem("Primary key and all subkeys", "all")
        self.scope.addItem("Primary key only", "primary")
        lay.addWidget(self.scope)
        lay.addWidget(label("Others see the new expiry only after you send them your updated public key.", "Muted"))
        self.progress = ProgressStrip()
        self.progress.cancel.setVisible(False)
        lay.addWidget(self.progress)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.go = primary_button("Apply")
        bb.addButton(self.go, QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self._apply)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _apply(self):
        secs, scope = self.seconds(), self.scope.currentData()
        self.go.setEnabled(False)
        task = Task(lambda cb: self.ctx.service.keys.set_expiry(self.key.fingerprint, secs, subkeys=scope,
                                                                channel=self.ctx.channel(cb)), self.ctx.broker)
        start_task(task, self._done, self._fail, self.progress, "Updating expiry")

    def _done(self, key):
        self.ctx.events.keys_changed.emit()
        self.ctx.events.message.emit("Expiry updated. Re-export and redistribute your public key.")
        self.accept()

    def _fail(self, e):
        self.go.setEnabled(True)
        show_error(self, e)


# --------------------------------------------------------------------------
# Revocation and deletion
# --------------------------------------------------------------------------

REVOCATION_TEXT = ("Revocation is permanent: a revoked key can no longer be used to encrypt to you or to make new "
                   "signatures that verify as valid.\n\nRevoking here updates THIS keyring only. Nobody else learns "
                   "about it until you send them your updated public key (or the revocation certificate). Copies "
                   "of your key elsewhere stay unrevoked until then.")


def revoke_flow(ctx: AppContext, key: KeyInfo, parent, *, use_stored: bool) -> None:
    if use_stored:
        p = ctx.service.keys.revocation_certificate_path(key.fingerprint)
        if not p:
            show_error(parent, InputRejected("No stored revocation certificate for this key in this keyring."))
            return
        cert = p.read_bytes()
    else:
        path, _ = QFileDialog.getOpenFileName(parent, "Revocation certificate", "", "Revocation (*.rev *.asc);;All files (*)")
        if not path:
            return
        if os.path.getsize(path) > 64 * 1024:
            show_error(parent, InputRejected("That file is too large to be a revocation certificate."))
            return
        cert = Path(path).read_bytes()
    d = ConfirmDialog("Revoke key", f"Revoke\n\n  {fmt_fingerprint(key.fingerprint)}\n  {key.display_name}\n\n{REVOCATION_TEXT}",
                      checks=["I understand this cannot be undone", "I will distribute the updated public key myself"],
                      typed="REVOKE", action="Revoke key", danger=True, parent=parent)
    if d.exec() != QDialog.Accepted:
        return
    task = Task(lambda cb: ctx.service.apply_revocation(key.fingerprint, cert, guard_strip_confirmed=True, callbacks=cb))
    start_task(task, lambda o: (ctx.events.keys_changed.emit(),
                                ctx.events.message.emit("Key revoked in this keyring. Export and share the updated public key.")),
               lambda e: show_error(parent, e, "Revocation failed"))


def delete_flow(ctx: AppContext, key: KeyInfo, parent) -> None:
    msg = (f"Delete\n\n  {fmt_fingerprint(key.fingerprint)}\n  {key.display_name}\n\nfrom this keyring.\n\n"
           "Deleting a key does NOT revoke it: other people can still encrypt to it and existing signatures still "
           "verify for them.")
    checks = ["I understand deletion is not revocation"]
    typed = None
    if key.has_secret:
        msg += ("\n\nThis includes the SECRET key. Without a backup, everything encrypted to this key - including "
                "past messages and files - becomes permanently inaccessible.")
        checks.append("I have a tested backup or accept losing access")
        typed = key.fingerprint[-8:]
    d = ConfirmDialog("Delete key", msg, checks=checks, typed=typed, action="Delete", danger=True, parent=parent)
    if d.exec() != QDialog.Accepted:
        return
    try:
        ctx.service.delete_key(key.fingerprint, include_secret=key.has_secret)
        ctx.events.keys_changed.emit()
        ctx.events.message.emit("Key deleted from this keyring (not revoked).")
    except LCError as e:
        show_error(parent, e)


# --------------------------------------------------------------------------
# Backup assistant
# --------------------------------------------------------------------------

class BackupDialog(QDialog):
    def __init__(self, ctx: AppContext, key: KeyInfo, parent=None):
        super().__init__(parent)
        self.ctx, self.key = ctx, key
        self.setWindowTitle("Backup assistant")
        self.setMinimumSize(760, 600)
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"Back up {key.display_name}\n{fmt_fingerprint(key.fingerprint)}", selectable=True))
        self.items = {}
        specs = [
            ("secret", "Protected private key", "SECRET. Exported by GnuPG and protected by the key's passphrase. "
             "With this file and the passphrase someone can read your messages and sign as you.", key.has_secret),
            ("public", "Public key", "Public. Safe to share.", True),
            ("revocation", "Revocation certificate", "SENSITIVE and unprotected: anyone with it can revoke your key. "
             "Store it apart from the secret key.", ctx.service.keys.revocation_certificate_path(key.fingerprint) is not None),
            ("contacts", "Contact labels and verification states", "PERSONAL metadata about who you communicate with. "
             "Encrypted to this key by default.", True),
        ]
        for k, title, desc, available in specs:
            cb = QCheckBox(title)
            cb.setChecked(available)
            cb.setEnabled(available)
            lay.addWidget(cb)
            lay.addWidget(label(desc + ("" if available else "  (not available)"), "Muted"))
            self.items[k] = cb
        self.encrypt_contacts = QCheckBox("Encrypt the contacts file to this key (OpenPGP)")
        self.encrypt_contacts.setChecked(True)
        lay.addWidget(self.encrypt_contacts)
        lay.addWidget(label("All files are standard GnuPG exports - no custom container is used. Prefer removable "
                            "or offline storage you control. Deleting files later is not secure erasure, "
                            "especially on SSDs and synchronised folders.", "Muted"))
        self.panel = ResultPanel("Backup")
        lay.addWidget(self.panel, 1)
        self.progress = ProgressStrip()
        lay.addWidget(self.progress)
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        self.go = primary_button("Choose folder and create backup…")
        self.test = QPushButton("Test restore of a backup…")
        bb.addButton(self.go, QDialogButtonBox.ActionRole)
        bb.addButton(self.test, QDialogButtonBox.ActionRole)
        self.go.clicked.connect(self._create)
        self.test.clicked.connect(lambda: self._test(None))
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _create(self):
        parent_dir = QFileDialog.getExistingDirectory(self, "Folder in which to create the backup folder")
        if not parent_dir:
            return
        sync = looks_synchronised(Path(parent_dir))
        msg = f"A new backup folder will be created inside\n\n  {parent_dir}\n"
        if sync:
            msg += "\n⚠ This looks like a cloud-synchronised folder."
        d = ConfirmDialog("Create backup", msg, checks=["I chose this location deliberately"] +
                          (["I accept that a synchronised folder may keep copies"] if sync else []),
                          action="Create backup", parent=self)
        if d.exec() != QDialog.Accepted:
            return
        opts = {k: cb.isChecked() for k, cb in self.items.items()}
        enc = self.encrypt_contacts.isChecked()
        task = Task(lambda cb: self.ctx.service.create_backup(
            self.key.fingerprint, parent_dir, include_secret=opts["secret"], include_public=opts["public"],
            include_revocation=opts["revocation"], include_contacts=opts["contacts"], encrypt_contacts=enc,
            confirmed=True, allow_synchronised=sync, channel=self.ctx.channel(cb), callbacks=cb), self.ctx.broker)
        start_task(task, self._created, lambda e: show_error(self, e, "Backup failed"), self.progress, "Creating backup")

    def _created(self, res):
        self.panel.clear()
        self.panel.add_row("Backup folder", "ok", "CREATED", res["folder"])
        for it in res["items"]:
            self.panel.add_row(it["file"], "info", it["sensitivity"], it["description"])
        secret = next((Path(res["folder"]) / i["file"] for i in res["items"] if i["file"].endswith("-SECRET.asc")), None)
        if secret:
            self.panel.add_text("Next: test that the backup restores and works (recommended).")
            self._test(secret)

    def _test(self, path: Path | None):
        if path is None:
            p, _ = QFileDialog.getOpenFileName(self, "Secret key backup to test", "", "Key files (*.asc *.gpg);;All files (*)")
            if not p:
                return
            path = Path(p)
        fpr = self.key.fingerprint
        task = Task(lambda cb: self.ctx.service.verify_backup(path, expected_fingerprint=fpr, callbacks=cb), self.ctx.broker)
        start_task(task, self._tested, lambda e: show_error(self, e, "Restore test failed"), self.progress,
                   "Restoring into a temporary test keyring")

    def _tested(self, report):
        self.panel.add_rule()
        self.panel.add_row("Restore test", "ok" if report.ok else "bad", "PASSED" if report.ok else "FAILED",
                           "Temporary keyring created, checked and destroyed.")
        for c in report.checks:
            self.panel.add_row(c.name, "ok" if c.ok else "bad", "OK" if c.ok else "FAILED", c.detail)


# --------------------------------------------------------------------------
# Archive inspection / extraction
# --------------------------------------------------------------------------

class ArchiveDialog(QDialog):
    def __init__(self, ctx: AppContext, tar_path: str, parent=None):
        super().__init__(parent)
        self.ctx, self.tar_path = ctx, tar_path
        self.setWindowTitle("Inspect and extract archive")
        self.setMinimumSize(760, 560)
        lay = QVBoxLayout(self)
        lay.addWidget(label(f"Archive: {tar_path}", selectable=True))
        try:
            self.insp = archive.inspect_archive(Path(tar_path))
        except LCError as e:
            self.insp = None
            lay.addWidget(label(f"✖ {e.message}"))
        table = QTableWidget(0, 3)
        table.setHorizontalHeaderLabels(["Entry", "Type", "Size"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        if self.insp:
            entries = self.insp.entries[:2000]
            table.setRowCount(len(entries))
            for i, e in enumerate(entries):
                for j, v in enumerate((e.name, e.kind, str(e.size))):
                    table.setItem(i, j, QTableWidgetItem(v))
            table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
            lay.addWidget(label(f"{len(self.insp.entries)} entries, {self.insp.total_bytes} bytes when extracted.", "Muted"))
            for p in self.insp.problems[:20]:
                lay.addWidget(label(f"✖ REFUSED: {p}"))
        lay.addWidget(table, 1)
        lay.addWidget(label("Only regular files and folders are extracted, into a new folder. Links, devices, absolute "
                            "paths and '..' entries are refused. Extracted files are not opened.", "Muted"))
        bb = QDialogButtonBox(QDialogButtonBox.Close)
        self.go = primary_button("Extract to a new folder…")
        self.go.setEnabled(bool(self.insp and self.insp.safe))
        bb.addButton(self.go, QDialogButtonBox.ActionRole)
        self.go.clicked.connect(self._extract)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)

    def _extract(self):
        d = QFileDialog.getExistingDirectory(self, "Extract into (a new sub-folder will be created)",
                                             str(Path(self.tar_path).parent))
        if not d:
            return
        try:
            dest = archive.extract_archive(Path(self.tar_path), Path(d))
        except LCError as e:
            show_error(self, e, "Extraction refused")
            return
        self.ctx.events.message.emit(f"Extracted to {dest}")
        self.accept()


# --------------------------------------------------------------------------
# Fingerprint check
# --------------------------------------------------------------------------

class FingerprintCheckDialog(QDialog):
    def __init__(self, key: KeyInfo, parent=None):
        super().__init__(parent)
        self.key = key
        self.setWindowTitle("Check fingerprint")
        self.setMinimumWidth(680)
        lay = QVBoxLayout(self)
        lay.addWidget(label("Compare this fingerprint with one obtained through an independent, trusted channel: in "
                            "person, a phone or video call you initiated, a printed business card, or a source you "
                            "already trust. Do not use a channel that arrived with the key itself (the same e-mail, "
                            "web page or chat message).", selectable=True))
        lay.addWidget(label(key.primary_uid.uid if key.primary_uid else "", "Muted", selectable=True))
        fp = fingerprint_label(key.fingerprint)
        fp.setStyleSheet("font-size: 17px;")
        lay.addWidget(fp)
        lay.addWidget(label("Paste or type the fingerprint you received (spaces are ignored):"))
        self.edit = QLineEdit()
        self.edit.setObjectName("Fingerprint")
        self.edit.textChanged.connect(self._compare)
        lay.addWidget(self.edit)
        self.result = label("", wrap=True)
        lay.addWidget(self.result)
        self.visual = QCheckBox("I compared every character visually / aloud instead")
        self.visual.toggled.connect(self._compare)
        lay.addWidget(self.visual)
        self.method = QComboBox()
        self.method.setEditable(True)
        self.method.addItems(["In person", "Phone call I initiated", "Video call", "Printed card / document",
                              "Existing trusted channel"])
        form = QFormLayout()
        form.addRow("How was it checked?", self.method)
        lay.addLayout(form)
        bb = QDialogButtonBox(QDialogButtonBox.Cancel)
        self.go = primary_button("Mark as fingerprint checked")
        bb.addButton(self.go, QDialogButtonBox.AcceptRole)
        bb.accepted.connect(self.accept)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self._compare()

    def _compare(self):
        typed = "".join(self.edit.text().split()).upper()
        match = typed == self.key.fingerprint
        if typed and not match:
            self.result.setText("✖ DOES NOT MATCH. Do not mark this key as checked.")
            self.result.setStyleSheet("color: #D8645B; font-weight: bold;")
        elif match:
            self.result.setText("✔ MATCHES the full fingerprint.")
            self.result.setStyleSheet("color: #4FAE78; font-weight: bold;")
        else:
            self.result.setText("")
        self.go.setEnabled(match or (self.visual.isChecked() and not typed))
