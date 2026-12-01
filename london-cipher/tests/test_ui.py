"""Offscreen UI tests: window structure, recipient picker behaviour, status
rendering never relies on colour alone, drop classification."""

import os

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
pytest.importorskip("PySide6")

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from london_cipher.ui import theme  # noqa: E402
from london_cipher.ui.common import ClipboardGuard, PassphraseBroker, ResultPanel, StatusRow, render_verification  # noqa: E402
from london_cipher.ui.context import AppContext, AppEvents  # noqa: E402

pytestmark = pytest.mark.ui


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance() or QApplication([])
    app.setStyleSheet(theme.STYLESHEET)
    return app


@pytest.fixture
def ctx(qapp, connected):
    alice, bob, _ = connected
    c = AppContext(service=alice.service, store=alice.store, broker=PassphraseBroker(), clipboard=ClipboardGuard(lambda: 0),
                   events=AppEvents())
    c.broker.provider = lambda req: alice.passphrase
    return c


def test_main_window_navigation(ctx):
    from london_cipher.ui.app import NAV, MainWindow
    w = MainWindow(ctx)
    assert NAV == ["Workspace", "Encrypt", "Decrypt", "Sign", "Verify", "Keys", "Contacts", "Activity", "Settings"]
    assert [w.nav.item(i).text().split()[-1] for i in range(w.nav.count())] == NAV
    for i, name in enumerate(NAV):
        w.nav.setCurrentRow(i)
        assert w.stack.currentWidget() is w.pages[name]
    w.close()


def test_recipient_selection_is_stable_when_keys_change(ctx, connected):
    from conftest import exchange
    from london_cipher.ui.pickers import RecipientPicker
    alice, bob, charlie = connected
    p = RecipientPicker(ctx)
    p.set_selected([bob.fingerprint])
    assert p.selected() == [bob.fingerprint]
    exchange(alice, charlie)  # a new key appears
    p.reload()
    assert p.selected() == [bob.fingerprint], "selection must not change automatically"
    texts = [p.list.item(i).text() for i in range(p.list.count())]
    assert any(bob.fingerprint[:4] in t for t in texts)
    # every listed key shows its full fingerprint, never a short ID only
    for i in range(p.list.count()):
        fpr = p.list.item(i).data(Qt.UserRole)
        assert len(fpr) == 40 and fpr[-4:] in p.list.item(i).text()


def test_verification_rendering_uses_words_not_only_colour(ctx, connected, workdir):
    alice, bob, _ = connected
    f = workdir / "x.txt"
    f.write_text("x")
    out = workdir / "o"
    out.mkdir()
    s = bob.service.sign_file(f, out, bob.fingerprint, callbacks=bob.cb())
    v = alice.service.verify_detached(f, s.output_path)
    panel = ResultPanel()
    render_verification(panel, v)
    rows = [r for r in panel.rows if isinstance(r, StatusRow)]
    by_title = {r.title_text: r for r in rows}
    assert by_title["Cryptographic validity"].word == "VALID"
    assert by_title["Signer identity (your label)"].word in ("UNVERIFIED", "FINGERPRINT CHECKED")
    assert by_title["Signer identity (your label)"].kind != by_title["Cryptographic validity"].kind or \
        by_title["Signer identity (your label)"].word != "VALID"
    for r in rows:
        if r.kind in ("ok", "bad", "warn") and r.title_text in ("Cryptographic validity", "Signer identity (your label)",
                                                                  "Signing key status"):
            assert r.word, f"{r.title_text} must carry a word, not only a colour"


def test_passphrase_broker_provider(ctx):
    from london_cipher.core.models import PassphraseRequest
    connected_pw = ctx.broker.provider(PassphraseRequest("K", "", False))
    assert ctx.broker.ask(PassphraseRequest("K", "", False)) == connected_pw


def test_drop_classification(workdir, connected):
    from london_cipher.ui.pages_crypto import classify_path
    alice, bob, _ = connected
    (workdir / "a.txt").write_text("plain")
    (workdir / "b.asc").write_bytes(alice.public_key())
    (workdir / "c.gpg").write_bytes(b"\x85\x01binary")
    (workdir / "d.asc").write_text("-----BEGIN PGP MESSAGE-----\n")
    (workdir / "e.sig").write_bytes(b"\x88")
    (workdir / "f.txt.asc").write_text("-----BEGIN PGP SIGNATURE-----\n")
    assert classify_path(str(workdir / "a.txt")) == "encrypt"
    assert classify_path(str(workdir / "b.asc")) == "import"
    assert classify_path(str(workdir / "c.gpg")) == "decrypt"
    assert classify_path(str(workdir / "d.asc")) == "decrypt"
    assert classify_path(str(workdir / "e.sig")) == "verify"
    assert classify_path(str(workdir / "f.txt.asc")) == "verify"
    assert classify_path(str(workdir)) == "folder"


def test_background_task_with_passphrase_and_progress(ctx, connected, workdir, qapp):
    """Exercise the real worker path: QThreadPool task -> isolated worker ->
    passphrase request -> broker -> result delivered back to the GUI thread."""
    import time
    from london_cipher.ui.common import ProgressStrip, Task, start_task
    alice, bob, _ = connected
    msg = bob.service.encrypt_message("hello alice", [alice.fingerprint])
    alice.service.forget_passphrases()
    asked = []
    ctx.broker.provider = lambda req: (asked.append(req), alice.passphrase)[1]
    results, errors = [], []
    strip = ProgressStrip()
    start_task(Task(lambda cb: ctx.service.decrypt_message(msg.ciphertext, callbacks=cb), ctx.broker),
               results.append, errors.append, strip, "Decrypting")
    deadline = time.time() + 60
    while not results and not errors and time.time() < deadline:
        qapp.processEvents()
        time.sleep(0.02)
    assert not errors, errors
    assert results[0].plaintext == b"hello alice" and results[0].integrity_ok
    assert asked, "passphrase must be requested through the broker"
    assert not strip.isVisible()
