"""Main window and application bootstrap."""

from __future__ import annotations

import logging
import os
import shutil
import sys
import tempfile
import traceback
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont, QIcon, QPainter, QPixmap, QColor
from PySide6.QtWidgets import (
    QApplication,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QMainWindow,
    QMessageBox,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from .. import APP_NAME, APP_TITLE, __version__
from ..core.backend import shutdown_keyring
from ..core.errors import LCError
from ..core.paths import app_data_dir, ensure_private_dir
from ..core.redact import install_redacting_logging, redact
from ..core.service import CipherService
from ..core.store import Store
from . import theme
from .common import ClipboardGuard, PassphraseBroker, brass_rule, label
from .context import AppContext, AppEvents
from .pages_crypto import DecryptPage, EncryptPage, SignPage, VerifyPage, WorkspacePage
from .pages_manage import ActivityPage, ContactsPage, KeysPage, SettingsPage

log = logging.getLogger("london_cipher.ui")

NAV = ["Workspace", "Encrypt", "Decrypt", "Sign", "Verify", "Keys", "Contacts", "Activity", "Settings"]
NAV_GLYPH = {"Workspace": "▣", "Encrypt": "▲", "Decrypt": "▼", "Sign": "✎", "Verify": "✔",
             "Keys": "⚿", "Contacts": "☺", "Activity": "≡", "Settings": "⚙"}


def app_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor(theme.NAVY))
    p.setPen(QColor(theme.BRASS))
    p.drawRoundedRect(2, 2, 60, 60, 10, 10)
    f = QFont("DejaVu Serif", 28)
    p.setFont(f)
    p.setPen(QColor(theme.IVORY))
    p.drawText(pm.rect(), Qt.AlignCenter, "LC")
    p.end()
    return QIcon(pm)


class MainWindow(QMainWindow):
    def __init__(self, ctx: AppContext):
        super().__init__()
        self.ctx = ctx
        self.setWindowTitle(APP_TITLE + ("  —  DEMONSTRATION KEYRING" if ctx.demo_info else ""))
        self.setWindowIcon(app_icon())
        self.resize(1360, 900)
        root = QWidget()
        lay = QHBoxLayout(root)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        nav = QWidget()
        nav.setObjectName("Nav")
        nav.setFixedWidth(230)
        nl = QVBoxLayout(nav)
        nl.setContentsMargins(0, 22, 0, 14)
        b = label("LONDON CIPHER", "Brand", wrap=False)
        b.setAlignment(Qt.AlignCenter)
        s = label("OPENPGP STUDIO", "BrandSub", wrap=False)
        s.setAlignment(Qt.AlignCenter)
        nl.addWidget(b)
        nl.addWidget(s)
        rule = brass_rule()
        nl.addSpacing(10)
        nl.addWidget(rule)
        nl.addSpacing(8)
        self.nav = QListWidget()
        self.nav.setObjectName("NavList")
        for name in NAV:
            self.nav.addItem(f"{NAV_GLYPH[name]}   {name}")
        nl.addWidget(self.nav, 1)
        foot = label(f"Offline · v{__version__}", "Muted", wrap=False)
        foot.setAlignment(Qt.AlignCenter)
        nl.addWidget(foot)
        lay.addWidget(nav)
        self.stack = QStackedWidget()
        lay.addWidget(self.stack, 1)
        self.setCentralWidget(root)
        self.pages = {
            "Workspace": WorkspacePage(ctx), "Encrypt": EncryptPage(ctx), "Decrypt": DecryptPage(ctx),
            "Sign": SignPage(ctx), "Verify": VerifyPage(ctx), "Keys": KeysPage(ctx), "Contacts": ContactsPage(ctx),
            "Activity": ActivityPage(ctx), "Settings": SettingsPage(ctx),
        }
        for name in NAV:
            self.stack.addWidget(self.pages[name])
        self.nav.currentRowChanged.connect(self._switch)
        self.nav.setCurrentRow(0)
        sb = self.statusBar()
        keyring = QLabel(f"⚿ {ctx.service.label}")
        keyring.setToolTip(str(ctx.service.home))
        mode = QLabel("Passphrases: " + ("agent pinentry" if ctx.service.passphrase_mode == "agent" else "in-app (loopback)"))
        sb.addPermanentWidget(mode)
        sb.addPermanentWidget(keyring)
        ctx.events.message.connect(lambda m: sb.showMessage(m, 12000))
        ctx.clipboard.message.connect(lambda m: sb.showMessage(m, 12000))
        ctx.events.navigate.connect(self.navigate)
        ctx.events.keys_changed.connect(self._keys_changed)
        ctx.events.contacts_changed.connect(self._keys_changed)
        ctx.events.activity_changed.connect(lambda: self.pages["Activity"].refresh())

    def _switch(self, row: int):
        name = NAV[row]
        self.stack.setCurrentWidget(self.pages[name])
        if name in ("Activity", "Workspace"):
            self.pages[name].refresh()

    def navigate(self, name: str, payload=None):
        self.nav.setCurrentRow(NAV.index(name))
        self.pages[name].accept_payload(payload)

    def _keys_changed(self):
        for name in ("Workspace", "Encrypt", "Sign", "Keys", "Contacts"):
            try:
                self.pages[name].refresh()
            except LCError as e:
                log.warning("refresh failed: %s", e.message)


def cleanup_stale_demo_dirs(max_age_hours: float = 6.0) -> int:
    """Remove disposable demo keyrings left behind by a killed session."""
    import time as _time
    base = Path("/tmp") if os.path.isdir("/tmp") else Path(tempfile.gettempdir())
    removed = 0
    for d in base.glob("lc-gui-demo-*"):
        try:
            st = d.stat()
            if (os.name == "posix" and st.st_uid != os.getuid()) or _time.time() - st.st_mtime < max_age_hours * 3600:
                continue
            for home in d.glob("*/gnupg"):
                shutdown_keyring(home)
            shutil.rmtree(d, ignore_errors=True)
            removed += 1
        except OSError:
            continue
    return removed


def build_context(*, demo_keyring: bool = False, existing_keyring: str | None = None,
                  parent_for_dialogs=None) -> tuple[AppContext, callable]:
    """Create service, store and helpers.  Returns (context, cleanup)."""
    data = ensure_private_dir(app_data_dir())
    cleanup_dirs: list[Path] = []
    demo_info = None
    if demo_keyring:
        from ..demo import prepare_demo_workspace
        cleanup_stale_demo_dirs()
        base = Path(tempfile.mkdtemp(prefix="lc-gui-demo-", dir="/tmp" if os.path.isdir("/tmp") else None))
        os.chmod(base, 0o700)
        demo_info = prepare_demo_workspace(base)
        cleanup_dirs.append(base)
        store = Store(Path(demo_info["alice_store"]))
        service = CipherService(Path(demo_info["alice_home"]), store=store, passphrase_mode="loopback",
                                label="Demo keyring (Alice) — DEVELOPMENT ONLY")
    else:
        store = Store(data / "london-cipher.sqlite3")
        mode = store.get_pref("passphrase_mode") or "auto"
        if existing_keyring or store.get_pref("keyring_mode") == "existing":
            home = Path(existing_keyring or store.get_pref("existing_keyring_path")).expanduser()
            service = CipherService(home, store=store, passphrase_mode=mode, managed=False,
                                    label="Existing GnuPG keyring (explicitly selected)")
        else:
            service = CipherService(data / "gnupg", store=store, passphrase_mode=mode, label="Application keyring")
    broker = PassphraseBroker(parent_for_dialogs)
    clipboard = ClipboardGuard(lambda: store.get_pref("clipboard_clear_seconds") or 0)
    ctx = AppContext(service=service, store=store, broker=broker, clipboard=clipboard, events=AppEvents(),
                     demo_info=demo_info)

    def cleanup():
        try:
            store.close()
        except Exception:
            pass
        if demo_info:
            for h in demo_info["homes"].values():
                shutdown_keyring(Path(h))
        for d in cleanup_dirs:
            shutil.rmtree(d, ignore_errors=True)
    return ctx, cleanup


def _install_excepthook(interactive: bool = True):
    def hook(exc_type, exc, tb):
        text = redact("".join(traceback.format_exception(exc_type, exc, tb)))
        log.error("Unhandled exception:\n%s", text)
        if not interactive:
            raise SystemExit(f"Unhandled exception in UI: {exc_type.__name__}")
        try:
            QMessageBox.critical(None, "Unexpected error", "An unexpected error occurred. Details were written to the "
                                 "redacted diagnostic log.")
        except Exception:
            pass
    sys.excepthook = hook


def run_app(*, demo_keyring: bool = False, existing_keyring: str | None = None, screenshots: str | None = None) -> int:
    app = QApplication.instance() or QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setStyleSheet(theme.STYLESHEET)
    app.setWindowIcon(app_icon())
    data = ensure_private_dir(app_data_dir())
    install_redacting_logging(str(data / "diagnostics.log"))
    _install_excepthook(interactive=not screenshots)
    try:
        ctx, cleanup = build_context(demo_keyring=demo_keyring or bool(screenshots), existing_keyring=existing_keyring)
    except LCError as e:
        QMessageBox.critical(None, "London Cipher cannot start", e.message + ("\n\n" + e.diagnostic if e.diagnostic else ""))
        return 2
    win = MainWindow(ctx)
    ctx.broker.parent_widget = win
    if screenshots:
        from .screenshots import capture_all
        QTimer.singleShot(300, lambda: capture_all(win, ctx, Path(screenshots), app))
    win.show()
    try:
        return app.exec()
    finally:
        cleanup()
