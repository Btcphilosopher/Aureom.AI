"""Keys, Contacts, Activity and Settings pages."""

from __future__ import annotations

import time

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QListWidget,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.capabilities import CAPABILITIES
from ..core.errors import LCError
from ..core.models import IDENTITY_TEXT, IdentityState, KeyInfo, fmt_fingerprint, fmt_time
from .common import (
    IDENTITY_WORD,
    ConfirmDialog,
    StatusRow,
    fingerprint_label,
    identity_kind,
    label,
    primary_button,
    section,
    show_error,
)
from .context import AppContext
from .dialogs import (
    BackupDialog,
    ExpiryDialog,
    FingerprintCheckDialog,
    ImportDialog,
    KeyCreatedDialog,
    KeyGenDialog,
    KeyStructureTable,
    delete_flow,
    export_secret_flow,
    revoke_flow,
    save_revocation_copy,
)
from .pages_crypto import Page


def _mono_item(text: str) -> QTableWidgetItem:
    it = QTableWidgetItem(text)
    f = it.font()
    f.setFamily("DejaVu Sans Mono")
    it.setFont(f)
    return it


class KeysPage(Page):
    title = "Keys"
    subtitle = "Your keys and the public keys of others in this keyring. Primary keys certify; subkeys sign or encrypt."

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        bar = QHBoxLayout()
        actions = [("Generate…", self._generate, True), ("Import…", self._import, False),
                   ("Export public…", self._export_public, False), ("Export SECRET…", self._export_secret, False),
                   ("Change expiry…", self._expiry, False), ("Revocation…", self._revocation, False),
                   ("Backup…", self._backup, False), ("Delete…", self._delete, False)]
        for text, fn, primary in actions:
            b = primary_button(text) if primary else QPushButton(text)
            if text.startswith("Delete") or text.startswith("Export SECRET"):
                b.setObjectName("Danger")
            b.clicked.connect(fn)
            bar.addWidget(b)
        bar.addStretch(1)
        self.body.addLayout(bar)
        split = QSplitter(Qt.Vertical)
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["Name", "E-mail", "Fingerprint", "Secret", "Expires", "Status"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.setAlternatingRowColors(True)
        self.table.itemSelectionChanged.connect(self._show_details)
        split.addWidget(self.table)
        self.details = QWidget()
        self.dl = QVBoxLayout(self.details)
        split.addWidget(self.details)
        split.setSizes([300, 360])
        self.body.addWidget(split, 1)
        self.keys: list[KeyInfo] = []
        self.refresh()

    def refresh(self):
        sel = self.current()
        self.keys = self.ctx.service.keys.list_keys()
        self.table.setRowCount(len(self.keys))
        for i, k in enumerate(self.keys):
            u = k.primary_uid
            vals = [u.name if u else "", u.email if u else "", fmt_fingerprint(k.fingerprint),
                    "YES" if k.has_secret else "no", fmt_time(k.expires) if k.expires else "never", ", ".join(k.status_labels)]
            for j, v in enumerate(vals):
                self.table.setItem(i, j, _mono_item(v) if j == 2 else QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)
        if sel:
            for i, k in enumerate(self.keys):
                if k.fingerprint == sel.fingerprint:
                    self.table.selectRow(i)
        self._show_details()

    def current(self) -> KeyInfo | None:
        rows = self.table.selectionModel().selectedRows() if self.table.selectionModel() else []
        if not rows or rows[0].row() >= len(self.keys):
            return None
        return self.keys[rows[0].row()]

    def _require(self) -> KeyInfo | None:
        k = self.current()
        if not k:
            show_error(self, LCError("Select a key first."), "No key selected")
        return k

    def _show_details(self):
        while self.dl.count():
            item = self.dl.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        k = self.current()
        if not k:
            self.dl.addWidget(label("Select a key to see its primary key, subkeys and user IDs.", "Muted"))
            return
        self.dl.addWidget(section("Key details"))
        self.dl.addWidget(fingerprint_label(k.fingerprint))
        for u in k.uids:
            self.dl.addWidget(label(f"User ID: {u.uid}  [{'revoked' if u.revoked else 'GnuPG validity: ' + u.validity}]",
                                    selectable=True))
        st = self.ctx.service.identity_state(k)
        self.dl.addWidget(StatusRow("Your identity label", identity_kind(st), IDENTITY_WORD[st], IDENTITY_TEXT[st]))
        self.dl.addWidget(StatusRow("GnuPG owner trust", "neutral", k.owner_trust.upper(),
                                    "GnuPG's own setting; London Cipher never changes it"))
        rev = self.ctx.service.keys.revocation_certificate_path(k.fingerprint) if k.has_secret else None
        if k.has_secret:
            self.dl.addWidget(StatusRow("Stored revocation certificate", "ok" if rev else "warn",
                                        "AVAILABLE" if rev else "NONE IN THIS KEYRING",
                                        "Created by GnuPG at generation" if rev else "Keep the one you saved elsewhere"))
        self.dl.addWidget(KeyStructureTable(k))

    def _generate(self):
        d = KeyGenDialog(self.ctx, self)
        if d.exec() == QDialog.Accepted and d.result_key:
            self.refresh()
            KeyCreatedDialog(self.ctx, d.result_key, self).exec()

    def _import(self):
        ImportDialog(self.ctx, self).exec()
        self.refresh()

    def _export_public(self):
        k = self._require()
        if not k:
            return
        d = QFileDialog.getExistingDirectory(self, "Folder for the public key")
        if d:
            try:
                p = self.ctx.service.export_public_to([k.fingerprint], d)
                self.ctx.events.message.emit(f"Public key exported to {p}")
            except LCError as e:
                show_error(self, e)

    def _export_secret(self):
        k = self._require()
        if k:
            if not k.has_secret:
                show_error(self, LCError("This keyring has no secret part for that key."))
                return
            export_secret_flow(self.ctx, k, self)

    def _expiry(self):
        k = self._require()
        if k:
            ExpiryDialog(self.ctx, k, self).exec()

    def _revocation(self):
        k = self._require()
        if not k:
            return
        items = ["Import a revocation certificate file and apply it"]
        if k.has_secret:
            items = ["Save a copy of GnuPG's stored revocation certificate", "Revoke now using the stored certificate"] + items
        choice, ok = QInputDialog.getItem(self, "Revocation", "What do you want to do?", items, 0, False)
        if not ok:
            return
        if choice.startswith("Save"):
            save_revocation_copy(self.ctx, k, self)
        elif choice.startswith("Revoke now"):
            revoke_flow(self.ctx, k, self, use_stored=True)
        else:
            revoke_flow(self.ctx, k, self, use_stored=False)

    def _backup(self):
        k = self._require()
        if k:
            BackupDialog(self.ctx, k, self).exec()

    def _delete(self):
        k = self._require()
        if k:
            delete_flow(self.ctx, k, self)


class ContactsPage(Page):
    title = "Contacts"
    subtitle = ("Associate people with full fingerprints and record how you verified them. These labels are London "
                "Cipher's own and are kept separate from GnuPG's trust model.")

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        explain = label("Check a fingerprint through an independent, trusted channel - in person, a call you started, "
                        "a printed card. A fingerprint received together with the key (same e-mail, same web page) "
                        "proves nothing.", "Muted")
        self.body.addWidget(explain)
        split = QSplitter(Qt.Horizontal)
        left = QWidget()
        ll = QVBoxLayout(left)
        self.list = QListWidget()
        self.list.currentRowChanged.connect(lambda _r: self._show())
        ll.addWidget(self.list, 1)
        nb = primary_button("New contact…")
        nb.clicked.connect(self._new)
        ll.addWidget(nb)
        split.addWidget(left)
        right = QWidget()
        self.rl = QVBoxLayout(right)
        split.addWidget(right)
        split.setSizes([260, 700])
        self.body.addWidget(split, 1)
        self.body.addWidget(section("Keys that share an e-mail address"))
        self.shared = label("", "Muted", selectable=True)
        self.body.addWidget(self.shared)
        self.contacts = []
        self.refresh()

    def refresh(self):
        cur = self.list.currentRow()
        self.contacts = self.ctx.store.contacts()
        self.list.blockSignals(True)
        self.list.clear()
        for c in self.contacts:
            self.list.addItem(f"{c.display_name}  ({len(c.keys)} key(s))")
        self.list.blockSignals(False)
        if self.contacts:
            self.list.setCurrentRow(min(max(cur, 0), len(self.contacts) - 1))
        self._show()
        by_email: dict[str, list[str]] = {}
        for k in self.ctx.service.keys.list_keys():
            for e in set(k.emails):
                by_email.setdefault(e, []).append(k.fingerprint)
        lines = [f"{e}: " + "; ".join(fmt_fingerprint(f) for f in fs) for e, fs in by_email.items() if len(fs) > 1]
        self.shared.setText("\n".join(lines) or "None. (London Cipher never chooses between such keys for you.)")

    def _clear_right(self):
        while self.rl.count():
            item = self.rl.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
            elif item.layout():
                while item.layout().count():
                    w = item.layout().takeAt(0).widget()
                    if w:
                        w.deleteLater()

    def _show(self):
        self._clear_right()
        r = self.list.currentRow()
        if r < 0 or r >= len(self.contacts):
            self.rl.addWidget(label("Create a contact, then link the full fingerprint of their key.", "Muted"))
            self.rl.addStretch(1)
            return
        c = self.contacts[r]
        self.rl.addWidget(label(c.display_name, "PageTitle"))
        if c.notes:
            self.rl.addWidget(label(c.notes, "Muted", selectable=True))
        table = QTableWidget(len(c.keys), 5)
        table.setHorizontalHeaderLabels(["Fingerprint", "Claimed identity on key", "Your label", "How checked", "Changed"])
        table.verticalHeader().setVisible(False)
        table.setEditTriggers(QTableWidget.NoEditTriggers)
        table.setSelectionBehavior(QTableWidget.SelectRows)
        for i, (fpr, state, method, changed) in enumerate(c.keys):
            try:
                key = self.ctx.service.keys.get(fpr)
                claimed = key.primary_uid.uid if key.primary_uid else ""
                eff = self.ctx.service.identity_state(key)
            except LCError:
                claimed, eff = "(key not in keyring)", IdentityState.UNKNOWN_KEY
            vals = [fmt_fingerprint(fpr), claimed, IDENTITY_WORD[eff], method, fmt_time(changed)]
            for j, v in enumerate(vals):
                table.setItem(i, j, _mono_item(v) if j == 0 else QTableWidgetItem(v))
        table.resizeColumnsToContents()
        table.horizontalHeader().setStretchLastSection(True)
        self.ktable = table
        self.rl.addWidget(table, 1)
        row = QHBoxLayout()
        for text, fn in (("Link key…", self._link), ("Check fingerprint…", self._check),
                         ("Approve locally", self._approve), ("Reset to unverified", self._reset),
                         ("Unlink key", self._unlink), ("Delete contact", self._delete)):
            b = QPushButton(text)
            b.clicked.connect(fn)
            row.addWidget(b)
        row.addStretch(1)
        w = QWidget()
        w.setLayout(row)
        self.rl.addWidget(w)
        self.rl.addWidget(label("States: Unverified · Fingerprint checked · Locally approved are your labels. "
                                "Revoked and Expired come from the key itself and override them.", "Muted"))

    def _contact(self):
        r = self.list.currentRow()
        return self.contacts[r] if 0 <= r < len(self.contacts) else None

    def _selected_fpr(self):
        c = self._contact()
        if not c:
            return None, None
        rows = self.ktable.selectionModel().selectedRows()
        if not rows:
            if len(c.keys) == 1:
                return c, c.keys[0][0]
            show_error(self, LCError("Select one of the contact's keys first."))
            return c, None
        return c, c.keys[rows[0].row()][0]

    def _changed(self):
        self.ctx.events.contacts_changed.emit()
        self.refresh()

    def _new(self):
        name, ok = QInputDialog.getText(self, "New contact", "Name for this contact (your label):")
        if ok and name.strip():
            self.ctx.store.add_contact(name.strip())
            self._changed()

    def _link(self):
        c = self._contact()
        if not c:
            return
        keys = [k for k in self.ctx.service.keys.list_keys()]
        items = [f"{k.display_name} — {k.fingerprint}" for k in keys]
        choice, ok = QInputDialog.getItem(self, "Link key", "Key (full fingerprint) to link to this contact:", items, 0, False)
        if ok and choice:
            self.ctx.store.link_key(c.id, choice.rsplit(" ", 1)[-1])
            self._changed()

    def _check(self):
        c, fpr = self._selected_fpr()
        if not fpr:
            return
        try:
            key = self.ctx.service.keys.get(fpr)
        except LCError as e:
            show_error(self, e)
            return
        d = FingerprintCheckDialog(key, self)
        if d.exec() == QDialog.Accepted:
            self.ctx.store.set_key_state(c.id, fpr, IdentityState.FINGERPRINT_CHECKED, d.method.currentText())
            self._changed()

    def _approve(self):
        c, fpr = self._selected_fpr()
        if not fpr:
            return
        d = ConfirmDialog("Approve locally", "Mark this key as locally approved by you. This is your own decision "
                          "recorded in London Cipher; it does not change GnuPG trust and is not visible to others.",
                          checks=["I have a reason to rely on this key"], action="Approve", parent=self)
        if d.exec() == QDialog.Accepted:
            self.ctx.store.set_key_state(c.id, fpr, IdentityState.LOCALLY_APPROVED, "locally approved")
            self._changed()

    def _reset(self):
        c, fpr = self._selected_fpr()
        if fpr:
            self.ctx.store.set_key_state(c.id, fpr, IdentityState.UNVERIFIED, "")
            self._changed()

    def _unlink(self):
        c, fpr = self._selected_fpr()
        if fpr:
            self.ctx.store.unlink_key(c.id, fpr)
            self._changed()

    def _delete(self):
        c = self._contact()
        if c:
            self.ctx.store.delete_contact(c.id)
            self._changed()


class ActivityPage(Page):
    title = "Activity"
    subtitle = ("A local record of operations: what was done, to which files and fingerprints, and the result. "
                "It never contains plaintext or passphrases. It is still sensitive metadata.")

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        row = QHBoxLayout()
        clear = QPushButton("Clear activity record…")
        clear.clicked.connect(self._clear)
        row.addWidget(clear)
        row.addStretch(1)
        self.body.addLayout(row)
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["Time (UTC)", "Operation", "Outcome", "Summary", "Fingerprints / files"])
        self.table.verticalHeader().setVisible(False)
        self.table.setEditTriggers(QTableWidget.NoEditTriggers)
        self.table.setAlternatingRowColors(True)
        self.body.addWidget(self.table, 1)
        self.refresh()

    def refresh(self):
        rows = self.ctx.store.activity()
        self.table.setRowCount(len(rows))
        for i, (ts, op, outcome, summary, details) in enumerate(rows):
            extra = []
            for k in ("recipients", "fingerprints", "signers"):
                for f in details.get(k) or []:
                    extra.append(f)
            if details.get("signer"):
                extra.append(f"signer {details['signer']}")
            if details.get("files"):
                extra.append("files: " + ", ".join(details["files"]))
            word = {"success": "✔ SUCCESS", "failed": "✖ FAILED", "cancelled": "○ CANCELLED"}.get(outcome, outcome.upper())
            for j, v in enumerate((time.strftime("%Y-%m-%d %H:%M:%S", time.gmtime(ts)), op, word, summary, "; ".join(extra))):
                self.table.setItem(i, j, QTableWidgetItem(v))
        self.table.resizeColumnsToContents()
        self.table.horizontalHeader().setStretchLastSection(True)

    def _clear(self):
        d = ConfirmDialog("Clear activity", "Delete the whole activity record from the local database? "
                          "(SQLite secure_delete is on, but this is not a guarantee of erasure on SSDs.)",
                          checks=["Clear the record"], action="Clear", parent=self)
        if d.exec() == QDialog.Accepted:
            self.ctx.store.clear_activity()
            self.refresh()


class SettingsPage(Page):
    title = "Settings"
    subtitle = "Keyring, passphrase entry, clipboard, recipient policy, records and backend capabilities."

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        st = ctx.store
        svc = ctx.service
        g = QGroupBox("Keyring")
        gl = QVBoxLayout(g)
        gl.addWidget(label(f"In use: {svc.label}\n{svc.home}", selectable=True))
        gl.addWidget(label("London Cipher uses its own dedicated keyring by default. Using your existing GnuPG keyring "
                           "is possible but must be chosen explicitly; it is never modified by London Cipher's managed "
                           "settings, but operations you perform will change it.", "Muted"))
        b = QPushButton("Use an existing GnuPG keyring…")
        b.clicked.connect(self._existing)
        b2 = QPushButton("Return to the application keyring")
        b2.clicked.connect(self._application)
        r = QHBoxLayout()
        r.addWidget(b)
        r.addWidget(b2)
        r.addStretch(1)
        gl.addLayout(r)
        self.body.addWidget(g)

        g = QGroupBox("Passphrase entry")
        gl = QFormLayout(g)
        self.pw_mode = QComboBox()
        for text, val in (("Automatic (graphical pinentry if installed, otherwise in-app)", "auto"),
                          ("GnuPG agent pinentry (passphrase never enters London Cipher)", "agent"),
                          ("In-app dialog passed to GnuPG (loopback)", "loopback")):
            self.pw_mode.addItem(text, val)
        self.pw_mode.setCurrentIndex(max(0, self.pw_mode.findData(st.get_pref("passphrase_mode"))))
        self.pw_mode.currentIndexChanged.connect(lambda _i: (st.set_pref("passphrase_mode", self.pw_mode.currentData()),
                                                             ctx.events.message.emit("Takes effect after restart.")))
        gl.addRow("Mode", self.pw_mode)
        gl.addRow("", label(f"Active now: {'agent pinentry' if svc.passphrase_mode == 'agent' else 'in-app (loopback)'}. "
                            "GnuPG's agent caches passphrases for a short time.", "Muted"))
        fb = QPushButton("Forget cached passphrases now")
        fb.clicked.connect(lambda: ctx.events.message.emit("gpg-agent cache cleared." if svc.forget_passphrases()
                                                           else "Could not reach gpg-agent."))
        gl.addRow("", fb)
        self.body.addWidget(g)

        g = QGroupBox("Clipboard")
        gl = QFormLayout(g)
        self.clip = QSpinBox()
        self.clip.setRange(0, 3600)
        self.clip.setSuffix(" s")
        self.clip.setValue(int(st.get_pref("clipboard_clear_seconds") or 0))
        self.clip.valueChanged.connect(lambda v: st.set_pref("clipboard_clear_seconds", int(v)))
        gl.addRow("Clear copied text after (0 = never)", self.clip)
        gl.addRow("", label("Copying is always an explicit action. Clipboard managers, remote-desktop tools and "
                            "synchronised clipboards may keep copies that London Cipher cannot clear.", "Muted"))
        self.body.addWidget(g)

        g = QGroupBox("Recipients and records")
        gl = QVBoxLayout(g)
        for key, text in (("require_verified_recipients", "Block encryption to recipients whose fingerprint I have not "
                           "checked or approved (default: warn and require acknowledgement)"),
                          ("activity_enabled", "Keep an activity record"),
                          ("activity_record_filenames", "Include file names in the activity record"),
                          ("default_armor_files", "Use ASCII armour for encrypted files by default")):
            cb = QCheckBox(text)
            cb.setChecked(bool(st.get_pref(key)))
            cb.toggled.connect(lambda on, k=key: st.set_pref(k, bool(on)))
            gl.addWidget(cb)
        self.body.addWidget(g)

        g = QGroupBox("Network")
        gl = QVBoxLayout(g)
        gl.addWidget(label("This release is fully offline. Key discovery (WKD, keyservers) is not included; the managed "
                           "keyring disables GnuPG's automatic retrieval. No plaintext, keys, contacts or fingerprints "
                           "are sent anywhere, and no cloud AI processing is used.", selectable=True))
        self.body.addWidget(g)

        g = QGroupBox("Backend capabilities")
        gl = QVBoxLayout(g)
        t = QTableWidget(len(CAPABILITIES), 4)
        t.setHorizontalHeaderLabels(["Capability", "Status", "Mechanism", "Notes"])
        t.verticalHeader().setVisible(False)
        t.setEditTriggers(QTableWidget.NoEditTriggers)
        for i, c in enumerate(CAPABILITIES):
            for j, k in enumerate(("area", "status", "mechanism", "notes")):
                t.setItem(i, j, QTableWidgetItem(c[k]))
        t.resizeColumnsToContents()
        t.setColumnWidth(3, 420)
        t.setMinimumHeight(360)
        gl.addWidget(t)
        self.body.addWidget(g)
        self.body.addStretch(1)

    def _existing(self):
        d = QFileDialog.getExistingDirectory(self, "Existing GnuPG home directory (e.g. ~/.gnupg)")
        if not d:
            return
        c = ConfirmDialog("Use existing keyring", f"Use the GnuPG keyring at\n\n  {d}\n\nLondon Cipher will read and "
                          "modify it when you import, generate, change or delete keys. Restart to apply.",
                          checks=["I explicitly want to use this existing keyring"], action="Use this keyring", parent=self)
        if c.exec() == QDialog.Accepted:
            self.ctx.store.set_pref("keyring_mode", "existing")
            self.ctx.store.set_pref("existing_keyring_path", d)
            self.ctx.events.message.emit("Existing keyring selected; restart London Cipher to use it.")

    def _application(self):
        self.ctx.store.set_pref("keyring_mode", "application")
        self.ctx.events.message.emit("Application keyring selected; restart London Cipher to apply.")
