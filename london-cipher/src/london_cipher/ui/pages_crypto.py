"""Workspace, Encrypt, Decrypt, Sign and Verify pages."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.backend import backend_versions
from ..core.errors import InputRejected, LCError
from ..core.isolation import Callbacks
from .common import (
    DropZone,
    ProgressStrip,
    ResultPanel,
    Task,
    brass_rule,
    card,
    error_rows,
    label,
    primary_button,
    render_decryption,
    render_encryption,
    render_sign,
    render_verification,
    reveal_in_folder,
    section,
    show_error,
    start_task,
)
from .context import AppContext
from .dialogs import ArchiveDialog, ImportDialog, RecipientReviewDialog
from .pickers import OwnKeyCombo, RecipientPicker


class Page(QWidget):
    title = ""
    subtitle = ""

    def __init__(self, ctx: AppContext):
        super().__init__()
        self.setObjectName("Page")
        self.ctx = ctx
        outer = QVBoxLayout(self)
        outer.setContentsMargins(26, 20, 26, 16)
        t = label(self.title, "PageTitle", wrap=False)
        outer.addWidget(t)
        outer.addWidget(label(self.subtitle, "PageSubtitle"))
        outer.addWidget(brass_rule())
        scroll = QScrollArea()
        scroll.setObjectName("Scroll")
        scroll.setWidgetResizable(True)
        body = QWidget()
        body.setObjectName("ScrollBody")
        self.body = QVBoxLayout(body)
        self.body.setContentsMargins(0, 10, 0, 0)
        scroll.setWidget(body)
        outer.addWidget(scroll, 1)

    def accept_payload(self, payload) -> None:  # pragma: no cover - overridden
        pass

    def refresh(self) -> None:  # pragma: no cover - overridden
        pass


def classify_path(path: str) -> str:
    p = Path(path)
    if p.is_dir():
        return "folder"
    low = p.name.lower()
    head = b""
    try:
        with open(p, "rb") as f:
            head = f.read(256)
    except OSError:
        return "unreadable"
    text = head.lstrip()
    if text.startswith(b"-----BEGIN PGP MESSAGE-----"):
        return "decrypt"
    if text.startswith(b"-----BEGIN PGP SIGNATURE-----") or low.endswith(".sig"):
        return "verify"
    if text.startswith(b"-----BEGIN PGP SIGNED MESSAGE-----"):
        return "verify-message"
    if text.startswith((b"-----BEGIN PGP PUBLIC KEY BLOCK-----", b"-----BEGIN PGP PRIVATE KEY BLOCK-----")):
        return "import"
    if low.endswith((".gpg", ".pgp")):
        return "decrypt"
    return "encrypt"


ACTION_TEXT = {"decrypt": "Decrypt", "verify": "Verify signature", "verify-message": "Verify signed message",
               "import": "Import key (preview first)", "encrypt": "Encrypt or sign", "folder": "Encrypt folder as archive",
               "unreadable": "Cannot read"}


class FileList(QWidget):
    """Explicitly selected files; directories only via the archive button."""

    def __init__(self, allow_folders: bool = False):
        super().__init__()
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.list = QListWidget()
        self.list.setMinimumHeight(90)
        self.list.setMaximumHeight(150)
        lay.addWidget(self.list)
        row = QHBoxLayout()
        add = QPushButton("Add files…")
        add.clicked.connect(self._add)
        row.addWidget(add)
        if allow_folders:
            fol = QPushButton("Add folder as archive…")
            fol.setToolTip("A folder is packed into a tar archive and encrypted as one file. "
                           "Links and special files are skipped and reported.")
            fol.clicked.connect(self._add_folder)
            row.addWidget(fol)
        rem = QPushButton("Remove selected")
        rem.clicked.connect(lambda: [self.list.takeItem(self.list.row(i)) for i in self.list.selectedItems()])
        clr = QPushButton("Clear")
        clr.clicked.connect(self.list.clear)
        row.addWidget(rem)
        row.addWidget(clr)
        row.addStretch(1)
        lay.addLayout(row)

    def _add(self):
        paths, _ = QFileDialog.getOpenFileNames(self, "Select files")
        self.add_paths(paths)

    def _add_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Folder to encrypt as an archive")
        if d:
            self.add_paths([d])

    def add_paths(self, paths):
        existing = set(self.paths())
        for p in paths:
            if p in existing:
                continue
            kind = "FOLDER → archive" if os.path.isdir(p) else f"{os.path.getsize(p)} bytes" if os.path.exists(p) else "missing"
            it = QListWidgetItem(f"{p}    ({kind})")
            it.setData(Qt.UserRole, p)
            self.list.addItem(it)

    def paths(self) -> list[str]:
        return [self.list.item(i).data(Qt.UserRole) for i in range(self.list.count())]


class OutputChooser(QWidget):
    def __init__(self):
        super().__init__()
        lay = QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self.same = QRadioButton("Next to each source file")
        self.chosen = QRadioButton("In this folder:")
        self.same.setChecked(True)
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        b = QPushButton("Choose…")
        b.clicked.connect(self._choose)
        lay.addWidget(self.same)
        lay.addWidget(self.chosen)
        lay.addWidget(self.path, 1)
        lay.addWidget(b)

    def _choose(self):
        d = QFileDialog.getExistingDirectory(self, "Output folder")
        if d:
            self.path.setText(d)
            self.chosen.setChecked(True)

    def folder_for(self, src: str) -> str:
        if self.chosen.isChecked() and self.path.text():
            return self.path.text()
        return str(Path(src).parent)


class BatchRunner:
    """Runs one operation per file sequentially, rendering one panel each."""

    def __init__(self, page: Page, results_layout: QVBoxLayout, progress: ProgressStrip):
        self.page, self.results, self.progress = page, results_layout, progress
        self.queue: list = []
        self.cancelled = False
        self.running = False
        progress.cancel_requested.connect(self._cancel_all)

    def clear(self):
        while self.results.count():
            w = self.results.takeAt(0).widget()
            if w:
                w.deleteLater()

    def run(self, jobs, render, operation: str, on_all_done=None):
        """jobs: list of (subject, fn(callbacks)->report)."""
        self.clear()
        self.queue = list(jobs)
        self.cancelled = False
        self.running = True
        self._render, self._op, self._done_cb = render, operation, on_all_done
        self._next()

    def _next(self):
        if not self.queue or self.cancelled:
            self.running = False
            if self._done_cb:
                self._done_cb()
            return
        subject, fn = self.queue.pop(0)
        panel = ResultPanel(subject)
        self.results.addWidget(panel)
        task = Task(fn, self.page.ctx.broker)

        def ok(report):
            self._render(panel, report)
            self.page.ctx.events.activity_changed.emit()
            self._next()

        def fail(err):
            error_rows(panel, err, self._op, subject)
            self.page.ctx.events.activity_changed.emit()
            self._next()
        start_task(task, ok, fail, self.progress, f"{self._op.capitalize()}: {Path(subject).name}")

    def _cancel_all(self):
        self.cancelled = True


# --------------------------------------------------------------------------
# Workspace
# --------------------------------------------------------------------------

class WorkspacePage(Page):
    title = "Workspace"
    subtitle = "Create or import keys → verify recipients → encrypt or sign → export → decrypt or verify → inspect results."

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        if ctx.demo_info:
            g = QVBoxLayout()
            g.addWidget(section("Demonstration keyring — development identities only"))
            g.addWidget(label("You are Alice in a disposable keyring that also holds Bob's and Charlie's public keys. "
                              "These keys and passphrases are random for this session and must never be used for real "
                              "communication.", selectable=True))
            g.addWidget(label(f"Alice's development passphrase: {ctx.demo_info['passphrases']['alice']}",
                              "Fingerprint", selectable=True))
            banner = card(g)
            banner.setObjectName("Banner")
            self.body.addWidget(banner)
        self.status = QGridLayout()
        self.body.addWidget(card(self.status))
        self.drop = DropZone("Drop files here to choose what to do with them")
        self.drop.files_dropped.connect(self._dropped)
        self.body.addWidget(self.drop)
        self.items = QVBoxLayout()
        self.body.addLayout(self.items)
        row = QHBoxLayout()
        for text, page in (("Encrypt a message", "Encrypt"), ("Decrypt a message", "Decrypt"),
                           ("Manage keys", "Keys"), ("Check a fingerprint", "Contacts")):
            b = QPushButton(text)
            b.clicked.connect(lambda _=False, p=page: ctx.events.navigate.emit(p, None))
            row.addWidget(b)
        row.addStretch(1)
        self.body.addLayout(row)
        self.body.addStretch(1)
        self.refresh()

    def refresh(self):
        while self.status.count():
            w = self.status.takeAt(0).widget()
            if w:
                w.deleteLater()
        svc = self.ctx.service
        try:
            v = backend_versions()
            backend = f"GnuPG {v.get('gnupg')} via GPGME {v.get('gpgme')} (Python binding {v.get('binding')})"
        except LCError as e:
            backend = f"UNAVAILABLE: {e.message}"
        keys = svc.keys.list_keys()
        own = [k for k in keys if k.has_secret]
        rows = [
            ("Keyring", f"{svc.label}: {svc.home}"),
            ("Backend", backend),
            ("Passphrase entry", "GnuPG agent with graphical pinentry" if svc.passphrase_mode == "agent"
             else "In-app dialog passed to GnuPG (loopback); never stored"),
            ("Network", "OFFLINE — no key discovery, no uploads (first release)"),
            ("Your keys", f"{len(own)} with secret part; {len(keys) - len(own)} public keys of others"),
        ]
        self.status.addWidget(section("Security status"), 0, 0, 1, 2)
        self.status.setColumnStretch(0, 0)
        self.status.setColumnStretch(1, 1)
        self.status.setColumnMinimumWidth(0, 160)
        for i, (k, val) in enumerate(rows, 1):
            self.status.addWidget(label(k, "Muted", wrap=False), i, 0)
            self.status.addWidget(label(val, selectable=True), i, 1)

    def _dropped(self, paths):
        while self.items.count():
            w = self.items.takeAt(0).widget()
            if w:
                w.deleteLater()
        groups: dict[str, list[str]] = {}
        for p in paths:
            groups.setdefault(classify_path(p), []).append(p)
        for kind, ps in groups.items():
            row = QHBoxLayout()
            names = ", ".join(Path(p).name for p in ps[:4]) + (f" and {len(ps) - 4} more" if len(ps) > 4 else "")
            row.addWidget(label(f"{len(ps)} item(s): {names}"), 1)
            if kind == "unreadable":
                row.addWidget(label("cannot be read", "Muted"))
            elif kind == "encrypt":
                for text, page in (("Encrypt…", "Encrypt"), ("Sign…", "Sign")):
                    b = QPushButton(text)
                    b.clicked.connect(lambda _=False, pg=page, x=ps: self.ctx.events.navigate.emit(pg, x))
                    row.addWidget(b)
            else:
                target = {"decrypt": "Decrypt", "verify": "Verify", "verify-message": "Verify", "folder": "Encrypt",
                          "import": "Keys"}[kind]
                b = primary_button(ACTION_TEXT[kind] + "…")
                if kind == "import":
                    b.clicked.connect(lambda _=False, x=ps: ImportDialog(self.ctx, self, initial_file=x[0]).exec())
                else:
                    b.clicked.connect(lambda _=False, pg=target, x=ps: self.ctx.events.navigate.emit(pg, x))
                row.addWidget(b)
            w = QWidget()
            w.setLayout(row)
            self.items.addWidget(w)


# --------------------------------------------------------------------------
# Encrypt
# --------------------------------------------------------------------------

class SymmetricPassphraseDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Choose a passphrase")
        lay = QVBoxLayout(self)
        lay.addWidget(label("Anyone who knows this passphrase can decrypt the result. Share it through a different "
                            "channel from the encrypted data. GnuPG protects it with its iterated and salted S2K."))
        self.a = QLineEdit()
        self.a.setEchoMode(QLineEdit.Password)
        self.b = QLineEdit()
        self.b.setEchoMode(QLineEdit.Password)
        self.a.setPlaceholderText("Passphrase")
        self.b.setPlaceholderText("Repeat passphrase")
        lay.addWidget(self.a)
        lay.addWidget(self.b)
        self.msg = label("", "Muted")
        lay.addWidget(self.msg)
        bb = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        bb.accepted.connect(self._ok)
        bb.rejected.connect(self.reject)
        lay.addWidget(bb)
        self.value = None

    def _ok(self):
        if not self.a.text() or self.a.text() != self.b.text():
            self.msg.setText("✖ The passphrases are empty or do not match.")
            return
        self.value = self.a.text()
        self.a.clear()
        self.b.clear()
        self.accept()


class EncryptPage(Page):
    title = "Encrypt"
    subtitle = "Encrypt messages or files to reviewed recipient keys, or with a passphrase as a separate mode."

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        mode_row = QHBoxLayout()
        self.pk = QRadioButton("Public-key encryption (recipients)")
        self.sym = QRadioButton("Passphrase only (symmetric)")
        self.pk.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.pk)
        grp.addButton(self.sym)
        mode_row.addWidget(self.pk)
        mode_row.addWidget(self.sym)
        mode_row.addStretch(1)
        self.body.addLayout(mode_row)
        self.recip_box = QWidget()
        rb = QVBoxLayout(self.recip_box)
        rb.setContentsMargins(0, 0, 0, 0)
        rb.addWidget(section("Recipients"))
        self.picker = RecipientPicker(ctx)
        rb.addWidget(self.picker)
        form = QFormLayout()
        self.self_combo = OwnKeyCombo(ctx, "encrypt", "(do not include one of my keys)")
        form.addRow("Also encrypt to my key", self.self_combo)
        rb.addLayout(form)
        self.body.addWidget(self.recip_box)
        form2 = QFormLayout()
        self.sign_combo = OwnKeyCombo(ctx, "sign", "(do not sign)")
        form2.addRow("Sign with", self.sign_combo)
        self.body.addLayout(form2)
        self.sym.toggled.connect(lambda on: self.recip_box.setVisible(not on))
        tabs = QTabWidget()
        # message tab
        mt = QWidget()
        ml = QVBoxLayout(mt)
        self.msg_in = QPlainTextEdit()
        self.msg_in.setPlaceholderText("Write the message to encrypt. Plain text only.")
        ml.addWidget(self.msg_in, 2)
        self.msg_go = primary_button("Review and encrypt message…")
        self.msg_go.clicked.connect(self._encrypt_message)
        ml.addWidget(self.msg_go, 0, Qt.AlignLeft)
        self.msg_out = QPlainTextEdit()
        self.msg_out.setObjectName("Mono")
        self.msg_out.setReadOnly(True)
        self.msg_out.setPlaceholderText("Armoured output appears here.")
        ml.addWidget(self.msg_out, 2)
        orow = QHBoxLayout()
        self.copy_btn = QPushButton("Copy")
        self.copy_btn.clicked.connect(lambda: ctx.clipboard.copy(self.msg_out.toPlainText(), "Encrypted message"))
        self.save_btn = QPushButton("Save…")
        self.save_btn.clicked.connect(self._save_message)
        orow.addWidget(self.copy_btn)
        orow.addWidget(self.save_btn)
        orow.addStretch(1)
        ml.addLayout(orow)
        self.msg_panel = ResultPanel()
        ml.addWidget(self.msg_panel)
        self.msg_progress = ProgressStrip()
        ml.addWidget(self.msg_progress)
        tabs.addTab(mt, "Message")
        # files tab
        ft = QWidget()
        fl = QVBoxLayout(ft)
        self.files = FileList(allow_folders=True)
        fl.addWidget(self.files)
        self.out = OutputChooser()
        fl.addWidget(self.out)
        self.armor = QCheckBox("ASCII armour (.asc) instead of binary (.gpg)")
        self.armor.setChecked(bool(ctx.store.get_pref("default_armor_files")))
        fl.addWidget(self.armor)
        fl.addWidget(label("Each file is encrypted independently. Sources are never modified or deleted; outputs never "
                           "overwrite existing files.", "Muted"))
        self.file_go = primary_button("Review and encrypt files…")
        self.file_go.clicked.connect(self._encrypt_files)
        fl.addWidget(self.file_go, 0, Qt.AlignLeft)
        self.file_progress = ProgressStrip()
        fl.addWidget(self.file_progress)
        self.results = QVBoxLayout()
        fl.addLayout(self.results)
        self.runner = BatchRunner(self, self.results, self.file_progress)
        fl.addStretch(1)
        tabs.addTab(ft, "Files")
        self.tabs = tabs
        self.body.addWidget(tabs, 1)

    def refresh(self):
        self.picker.reload()
        self.self_combo.reload()
        self.sign_combo.reload()

    def accept_payload(self, payload):
        if payload:
            self.tabs.setCurrentIndex(1)
            self.files.add_paths(payload)

    def _recipients(self) -> list[str]:
        r = self.picker.selected()
        me = self.self_combo.fingerprint()
        if me and me not in r:
            r.append(me)
        return r

    def _review(self, subject: str) -> tuple[bool, list[str], str | None, Callbacks | None]:
        symmetric = self.sym.isChecked()
        recips = [] if symmetric else self._recipients()
        signer = self.sign_combo.fingerprint()
        if not symmetric and not recips:
            show_error(self, InputRejected("Select at least one recipient."), "No recipients")
            return False, [], None, None
        d = RecipientReviewDialog(self.ctx, recips, signer=signer, symmetric=symmetric, subject=subject, parent=self)
        if d.exec() != QDialog.Accepted:
            return False, [], None, None
        pw_cb = None
        if symmetric and self.ctx.service.passphrase_mode == "loopback":
            sd = SymmetricPassphraseDialog(self)
            if sd.exec() != QDialog.Accepted:
                return False, [], None, None
            value = sd.value
            broker = self.ctx.broker
            pw_cb = lambda req: value if not req.uid_hint else broker.ask(req)  # noqa: E731
        return True, recips, signer, pw_cb

    def _encrypt_message(self):
        text = self.msg_in.toPlainText()
        if not text:
            return
        ok, recips, signer, pw_cb = self._review(f"a message of {len(text)} characters")
        if not ok:
            return
        symmetric = self.sym.isChecked()

        def fn(cb):
            if pw_cb:
                cb = Callbacks(progress=cb.progress, passphrase=pw_cb, cancel_event=cb.cancel_event)
            return self.ctx.service.encrypt_message(text, recips, signer=signer, symmetric=symmetric, callbacks=cb)

        def done(rep):
            self.msg_out.setPlainText(rep.ciphertext.decode("ascii"))
            render_encryption(self.msg_panel, rep)
            self.ctx.events.activity_changed.emit()

        start_task(Task(fn, self.ctx.broker), done, lambda e: error_rows(self.msg_panel, e, "encrypt", "message"),
                   self.msg_progress, "Encrypting message")

    def _save_message(self):
        text = self.msg_out.toPlainText()
        if not text:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save encrypted message", "message.asc")
        if path:
            if os.path.exists(path):
                show_error(self, InputRejected("That file exists; choose a new name (files are never overwritten)."))
                return
            fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
            with os.fdopen(fd, "w", encoding="ascii") as f:
                f.write(text)
            self.ctx.events.message.emit(f"Saved {path}")

    def _encrypt_files(self):
        paths = self.files.paths()
        if not paths:
            return
        ok, recips, signer, pw_cb = self._review(f"{len(paths)} item(s): " + ", ".join(Path(p).name for p in paths[:5]))
        if not ok:
            return
        symmetric, armor = self.sym.isChecked(), self.armor.isChecked()
        jobs = []
        for p in paths:
            out = self.out.folder_for(p)

            def fn(cb, p=p, out=out):
                if pw_cb:
                    cb = Callbacks(progress=cb.progress, passphrase=pw_cb, cancel_event=cb.cancel_event)
                if os.path.isdir(p):
                    return self.ctx.service.encrypt_folder(p, out, recips, signer=signer, armor=armor,
                                                           symmetric=symmetric, callbacks=cb)
                return self.ctx.service.encrypt_file(p, out, recips, signer=signer, armor=armor, symmetric=symmetric,
                                                     callbacks=cb)
            jobs.append((p, fn))
        self.file_go.setEnabled(False)
        self.runner.run(jobs, render_encryption, "encrypt", lambda: self.file_go.setEnabled(True))


# --------------------------------------------------------------------------
# Decrypt
# --------------------------------------------------------------------------

class DecryptPage(Page):
    title = "Decrypt"
    subtitle = "Decrypt messages or files. Output is withheld until GnuPG confirms integrity, and is never opened automatically."

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        tabs = QTabWidget()
        mt = QWidget()
        ml = QVBoxLayout(mt)
        self.msg_in = QPlainTextEdit()
        self.msg_in.setObjectName("Mono")
        self.msg_in.setPlaceholderText("-----BEGIN PGP MESSAGE-----\n…")
        ml.addWidget(self.msg_in, 2)
        go = primary_button("Decrypt message")
        go.clicked.connect(self._decrypt_message)
        ml.addWidget(go, 0, Qt.AlignLeft)
        self.msg_progress = ProgressStrip()
        ml.addWidget(self.msg_progress)
        self.msg_panel = ResultPanel()
        ml.addWidget(self.msg_panel)
        ml.addWidget(section("Decrypted content (plain text, not rendered)"))
        self.msg_out = QPlainTextEdit()
        self.msg_out.setReadOnly(True)
        ml.addWidget(self.msg_out, 2)
        row = QHBoxLayout()
        c = QPushButton("Copy plaintext")
        c.clicked.connect(lambda: ctx.clipboard.copy(self.msg_out.toPlainText(), "Plaintext"))
        s = QPushButton("Save plaintext…")
        s.clicked.connect(self._save_plain)
        clr = QPushButton("Clear")
        clr.clicked.connect(lambda: (self.msg_out.clear(), self.msg_in.clear(), self.msg_panel.clear(),
                                     self.msg_panel.setVisible(False)))
        row.addWidget(c)
        row.addWidget(s)
        row.addWidget(clr)
        row.addStretch(1)
        ml.addLayout(row)
        tabs.addTab(mt, "Message")
        ft = QWidget()
        fl = QVBoxLayout(ft)
        self.files = FileList()
        fl.addWidget(self.files)
        self.out = OutputChooser()
        fl.addWidget(self.out)
        self.go = primary_button("Decrypt files")
        self.go.clicked.connect(self._decrypt_files)
        fl.addWidget(self.go, 0, Qt.AlignLeft)
        self.progress = ProgressStrip()
        fl.addWidget(self.progress)
        self.results = QVBoxLayout()
        fl.addLayout(self.results)
        self.runner = BatchRunner(self, self.results, self.progress)
        fl.addStretch(1)
        tabs.addTab(ft, "Files")
        self.tabs = tabs
        self.body.addWidget(tabs, 1)
        self._plain = b""

    def accept_payload(self, payload):
        if payload:
            self.tabs.setCurrentIndex(1)
            self.files.add_paths(payload)

    def _decrypt_message(self):
        data = self.msg_in.toPlainText().strip()
        if not data:
            return
        self.msg_out.clear()

        def done(rep):
            render_decryption(self.msg_panel, rep)
            self._plain = rep.plaintext or b""
            try:
                text = self._plain.decode("utf-8")
                if "\x00" in text:
                    raise UnicodeDecodeError("utf-8", b"", 0, 1, "NUL")
                self.msg_out.setPlainText(text)
            except UnicodeDecodeError:
                self.msg_out.setPlainText(f"[Binary content, {len(self._plain)} bytes — not displayed. "
                                          "Use 'Save plaintext' to write it to a file.]")
            self.ctx.events.activity_changed.emit()

        start_task(Task(lambda cb: self.ctx.service.decrypt_message(data, callbacks=cb), self.ctx.broker), done,
                   lambda e: error_rows(self.msg_panel, e, "decrypt", "message"), self.msg_progress, "Decrypting")

    def _save_plain(self):
        if not self._plain:
            return
        path, _ = QFileDialog.getSaveFileName(self, "Save decrypted content", "decrypted.txt")
        if not path:
            return
        if os.path.exists(path):
            show_error(self, InputRejected("That file exists; choose a new name."))
            return
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(self._plain)
        self.ctx.events.message.emit(f"Saved {path} (private file)")

    def _decrypt_files(self):
        paths = self.files.paths()
        if not paths:
            return
        jobs = [(p, (lambda cb, p=p: self.ctx.service.decrypt_file(p, self.out.folder_for(p), callbacks=cb)))
                for p in paths]

        def render(panel, rep):
            render_decryption(panel, rep)
            row = QHBoxLayout()
            b = QPushButton("Show containing folder")
            b.clicked.connect(lambda: reveal_in_folder(rep.output_path))
            row.addWidget(b)
            if rep.looks_like_archive:
                a = QPushButton("Inspect and extract archive…")
                a.clicked.connect(lambda: ArchiveDialog(self.ctx, rep.output_path, self).exec())
                row.addWidget(a)
            row.addStretch(1)
            w = QWidget()
            w.setLayout(row)
            panel.add(w)
        self.go.setEnabled(False)
        self.runner.run(jobs, render, "decrypt", lambda: self.go.setEnabled(True))


# --------------------------------------------------------------------------
# Sign
# --------------------------------------------------------------------------

class SignPage(Page):
    title = "Sign"
    subtitle = "Create detached signatures for files, or clearsign a text message."

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        form = QFormLayout()
        self.signer = OwnKeyCombo(ctx, "sign", "(choose a signing key)")
        form.addRow("Sign with", self.signer)
        self.body.addLayout(form)
        tabs = QTabWidget()
        ft = QWidget()
        fl = QVBoxLayout(ft)
        self.files = FileList()
        fl.addWidget(self.files)
        self.out = OutputChooser()
        fl.addWidget(self.out)
        self.armor = QCheckBox("Armoured signature (.asc); otherwise binary (.sig)")
        self.armor.setChecked(True)
        fl.addWidget(self.armor)
        self.go = primary_button("Create detached signatures")
        self.go.clicked.connect(self._sign_files)
        fl.addWidget(self.go, 0, Qt.AlignLeft)
        self.progress = ProgressStrip()
        fl.addWidget(self.progress)
        self.results = QVBoxLayout()
        fl.addLayout(self.results)
        self.runner = BatchRunner(self, self.results, self.progress)
        fl.addStretch(1)
        tabs.addTab(ft, "Files (detached)")
        mt = QWidget()
        ml = QVBoxLayout(mt)
        self.msg_in = QPlainTextEdit()
        self.msg_in.setPlaceholderText("Text to clearsign")
        ml.addWidget(self.msg_in, 1)
        g = primary_button("Clearsign message")
        g.clicked.connect(self._sign_message)
        ml.addWidget(g, 0, Qt.AlignLeft)
        self.msg_out = QPlainTextEdit()
        self.msg_out.setObjectName("Mono")
        self.msg_out.setReadOnly(True)
        ml.addWidget(self.msg_out, 1)
        cp = QPushButton("Copy")
        cp.clicked.connect(lambda: ctx.clipboard.copy(self.msg_out.toPlainText(), "Signed message"))
        ml.addWidget(cp, 0, Qt.AlignLeft)
        self.msg_panel = ResultPanel()
        ml.addWidget(self.msg_panel)
        self.msg_progress = ProgressStrip()
        ml.addWidget(self.msg_progress)
        tabs.addTab(mt, "Message (clearsign)")
        self.tabs = tabs
        self.body.addWidget(tabs, 1)

    def refresh(self):
        self.signer.reload()

    def accept_payload(self, payload):
        if payload:
            self.tabs.setCurrentIndex(0)
            self.files.add_paths(payload)

    def _signer(self):
        s = self.signer.fingerprint()
        if not s:
            show_error(self, InputRejected("Choose one of your keys to sign with."), "No signing key")
        return s

    def _sign_files(self):
        s = self._signer()
        paths = self.files.paths()
        if not s or not paths:
            return
        armor = self.armor.isChecked()
        jobs = [(p, (lambda cb, p=p: self.ctx.service.sign_file(p, self.out.folder_for(p), s, armor=armor, callbacks=cb)))
                for p in paths]
        self.go.setEnabled(False)
        self.runner.run(jobs, render_sign, "sign", lambda: self.go.setEnabled(True))

    def _sign_message(self):
        s = self._signer()
        text = self.msg_in.toPlainText()
        if not s or not text:
            return

        def done(rep):
            self.msg_out.setPlainText(rep.signature.decode("utf-8", "replace"))
            render_sign(self.msg_panel, rep)
            self.ctx.events.activity_changed.emit()
        start_task(Task(lambda cb: self.ctx.service.sign_message(text, s, callbacks=cb), self.ctx.broker), done,
                   lambda e: error_rows(self.msg_panel, e, "sign", "message"), self.msg_progress, "Signing")


# --------------------------------------------------------------------------
# Verify
# --------------------------------------------------------------------------

class VerifyPage(Page):
    title = "Verify"
    subtitle = "Check signatures. Cryptographic validity and the signer's identity are reported separately."

    def __init__(self, ctx: AppContext):
        super().__init__(ctx)
        tabs = QTabWidget()
        dt = QWidget()
        dl = QGridLayout(dt)
        self.data = QLineEdit()
        self.sig = QLineEdit()
        b1 = QPushButton("Choose…")
        b1.clicked.connect(self._choose_data)
        b2 = QPushButton("Choose…")
        b2.clicked.connect(lambda: self._choose(self.sig, "Signature file"))
        dl.addWidget(label("Signed file", wrap=False), 0, 0)
        dl.addWidget(self.data, 0, 1)
        dl.addWidget(b1, 0, 2)
        dl.addWidget(label("Detached signature", wrap=False), 1, 0)
        dl.addWidget(self.sig, 1, 1)
        dl.addWidget(b2, 1, 2)
        go = primary_button("Verify")
        go.clicked.connect(self._verify_detached)
        dl.addWidget(go, 2, 1, Qt.AlignLeft)
        self.progress = ProgressStrip()
        dl.addWidget(self.progress, 3, 0, 1, 3)
        self.panel = ResultPanel()
        dl.addWidget(self.panel, 4, 0, 1, 3)
        dl.setRowStretch(5, 1)
        tabs.addTab(dt, "Detached signature")
        mt = QWidget()
        ml = QVBoxLayout(mt)
        self.msg_in = QPlainTextEdit()
        self.msg_in.setObjectName("Mono")
        self.msg_in.setPlaceholderText("-----BEGIN PGP SIGNED MESSAGE-----\n…")
        ml.addWidget(self.msg_in, 1)
        g = primary_button("Verify message")
        g.clicked.connect(self._verify_message)
        ml.addWidget(g, 0, Qt.AlignLeft)
        self.msg_progress = ProgressStrip()
        ml.addWidget(self.msg_progress)
        self.msg_panel = ResultPanel()
        ml.addWidget(self.msg_panel)
        ml.addWidget(section("Signed content as verified (plain text)"))
        self.msg_out = QPlainTextEdit()
        self.msg_out.setReadOnly(True)
        ml.addWidget(self.msg_out, 1)
        tabs.addTab(mt, "Signed message")
        self.tabs = tabs
        self.body.addWidget(tabs, 1)

    def _choose(self, edit, title):
        p, _ = QFileDialog.getOpenFileName(self, title)
        if p:
            edit.setText(p)

    def _choose_data(self):
        self._choose(self.data, "Signed file")
        self._guess_sig()

    def _guess_sig(self):
        d = self.data.text()
        if d and not self.sig.text():
            for ext in (".asc", ".sig"):
                if os.path.exists(d + ext):
                    self.sig.setText(d + ext)
                    break

    def accept_payload(self, payload):
        if not payload:
            return
        for p in payload:
            kind = classify_path(p)
            if kind == "verify":
                self.sig.setText(p)
                base = p[:-4] if p.lower().endswith((".asc", ".sig")) else ""
                if base and os.path.exists(base) and not self.data.text():
                    self.data.setText(base)
            elif kind == "verify-message":
                self.tabs.setCurrentIndex(1)
                try:
                    if os.path.getsize(p) <= 16 * 2**20:
                        self.msg_in.setPlainText(Path(p).read_text("utf-8", "replace"))
                except OSError:
                    pass
            else:
                self.data.setText(p)
                self._guess_sig()

    def _verify_detached(self):
        d, s = self.data.text(), self.sig.text()
        if not d or not s:
            return
        start_task(Task(lambda cb: self.ctx.service.verify_detached(d, s, callbacks=cb)),
                   lambda v: (render_verification(self.panel, v), self.ctx.events.activity_changed.emit()),
                   lambda e: error_rows(self.panel, e, "verify", Path(d).name), self.progress, "Verifying")

    def _verify_message(self):
        text = self.msg_in.toPlainText()
        if not text.strip():
            return

        def done(v):
            render_verification(self.msg_panel, v, "Message verification")
            self.msg_out.setPlainText((v.plaintext or b"").decode("utf-8", "replace"))
            self.ctx.events.activity_changed.emit()
        start_task(Task(lambda cb: self.ctx.service.verify_message(text, callbacks=cb)), done,
                   lambda e: error_rows(self.msg_panel, e, "verify", "message"), self.msg_progress, "Verifying")
