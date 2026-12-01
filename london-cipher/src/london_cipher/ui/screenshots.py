"""Drive the real UI on a demonstration keyring and save screenshots.

Used for documentation and as an end-to-end UI check:
    QT_QPA_PLATFORM=offscreen london-cipher --screenshots DIR
Passphrase prompts are answered with the random development passphrases of
the disposable demo identities (never real keys)."""

from __future__ import annotations

import json
import os
import traceback
from pathlib import Path

from PySide6.QtWidgets import QApplication

from ..core.isolation import Callbacks
from ..core.service import CipherService
from .common import render_decryption, render_encryption, render_sign, render_verification
from .dialogs import FingerprintCheckDialog, ImportDialog, KeyCreatedDialog, KeyGenDialog, RecipientReviewDialog


def _pump(app, n=8):
    for _ in range(n):
        app.processEvents()


def capture_all(win, ctx, out: Path, app: QApplication) -> None:
    out.mkdir(parents=True, exist_ok=True)
    log = []
    try:
        info = ctx.demo_info
        pw = info["passphrases"]["alice"]
        ctx.broker.provider = lambda req: pw
        svc = ctx.service
        alice, bob, charlie = (info["fingerprints"][k] for k in ("alice", "bob", "charlie"))
        work = Path(info["alice_home"]).parent.parent / "files"
        work.mkdir(exist_ok=True)

        def shot(name, widget=None):
            _pump(app)
            (widget or win).grab().save(str(out / f"{name}.png"))
            log.append(name)

        win.navigate("Workspace")
        shot("01-workspace")

        # Keys page with Alice's key selected
        win.navigate("Keys")
        kp = win.pages["Keys"]
        for i, k in enumerate(kp.keys):
            if k.fingerprint == alice:
                kp.table.selectRow(i)
        shot("02-keys")

        # Encrypt a message to Bob (+ Alice), signed by Alice
        win.navigate("Encrypt")
        ep = win.pages["Encrypt"]
        ep.picker.set_selected([bob])
        ep.sign_combo.setCurrentIndex(max(0, ep.sign_combo.findData(alice)))
        text = "Bob — the Thames Wharf contract is attached separately. Call me before signing. — Alice"
        ep.msg_in.setPlainText(text)
        rd = RecipientReviewDialog(ctx, [bob, alice], signer=alice, symmetric=False, subject="a message of 92 characters",
                                   parent=win)
        rd.resize(1000, 560)
        rd.show()
        shot("03-encrypt-review", rd)
        rd.close()
        rep = svc.encrypt_message(text, [bob, alice], signer=alice, callbacks=Callbacks(passphrase=lambda r: pw))
        ep.msg_out.setPlainText(rep.ciphertext.decode())
        render_encryption(ep.msg_panel, rep)
        shot("04-encrypt-result")

        # Decrypt (Alice included herself)
        win.navigate("Decrypt")
        dp = win.pages["Decrypt"]
        dp.msg_in.setPlainText(rep.ciphertext.decode())
        drep = svc.decrypt_message(rep.ciphertext, callbacks=Callbacks(passphrase=lambda r: pw))
        render_decryption(dp.msg_panel, drep)
        dp.msg_out.setPlainText(drep.plaintext.decode())
        shot("05-decrypt-message")

        # Bob signs a file; Alice verifies (valid, identity unverified), then tampered
        doc = work / "Thames Wharf contract.pdf"
        doc.write_bytes(b"%PDF-1.7 demo\n" + os.urandom(50_000))
        bob_svc = CipherService(Path(info["homes"]["bob"]), passphrase_mode="loopback")
        bpw = info["passphrases"]["bob"]
        srep = bob_svc.sign_file(doc, work, bob, armor=True, callbacks=Callbacks(passphrase=lambda r: bpw))
        win.navigate("Verify")
        vp = win.pages["Verify"]
        vp.data.setText(str(doc))
        vp.sig.setText(srep.output_path)
        v = svc.verify_detached(doc, srep.output_path)
        render_verification(vp.panel, v)
        shot("06-verify-valid-unverified")
        tampered = work / "Thames Wharf contract (modified).pdf"
        b = bytearray(doc.read_bytes())
        b[2000] ^= 1
        tampered.write_bytes(bytes(b))
        vp.data.setText(str(tampered))
        render_verification(vp.panel, svc.verify_detached(tampered, srep.output_path))
        shot("07-verify-tampered")

        # Sign page
        win.navigate("Sign")
        sp = win.pages["Sign"]
        sp.signer.setCurrentIndex(max(0, sp.signer.findData(alice)))
        own_doc = work / "board minutes.txt"
        own_doc.write_text("Minutes\n")
        sp.files.add_paths([str(own_doc)])
        render_sign(sp.msg_panel, svc.sign_message("Approved.", alice, callbacks=Callbacks(passphrase=lambda r: pw)))
        shot("08-sign")

        # File decrypt with integrity failure
        win.navigate("Decrypt")
        dp.tabs.setCurrentIndex(1)
        f = work / "ledger.csv"
        f.write_bytes(os.urandom(300_000))
        erep = svc.encrypt_file(f, work, [alice])
        ct = bytearray(Path(erep.output_path).read_bytes())
        ct[len(ct) // 2] ^= 1
        bad = work / "ledger-corrupted.csv.gpg"
        bad.write_bytes(bytes(ct))
        dp.files.add_paths([erep.output_path, str(bad)])
        from .common import ResultPanel, error_rows
        dp.runner.clear()
        p1 = ResultPanel(erep.output_path)
        dp.results.addWidget(p1)
        render_decryption(p1, svc.decrypt_file(erep.output_path, work / "out" if (work / "out").mkdir() or True else work,
                                               callbacks=Callbacks(passphrase=lambda r: pw)))
        p2 = ResultPanel(str(bad))
        dp.results.addWidget(p2)
        try:
            svc.decrypt_file(bad, work / "out", callbacks=Callbacks(passphrase=lambda r: pw))
        except Exception as e:  # expected integrity failure
            error_rows(p2, e, "decrypt", bad.name)
        shot("09-decrypt-files-integrity")

        # Contacts with a fingerprint check
        cid = ctx.store.add_contact("Bob (demo)")
        ctx.store.link_key(cid, bob)
        ctx.events.contacts_changed.emit()
        win.navigate("Contacts")
        shot("10-contacts")
        fd = FingerprintCheckDialog(svc.keys.get(bob), win)
        fd.edit.setText(bob[:20] + " " + bob[20:])
        fd.show()
        shot("11-fingerprint-check", fd)
        fd.close()

        # Import preview of Charlie's key (already imported -> shows warnings)
        imp = ImportDialog(ctx, win)
        imp.resize(900, 700)
        imp.data = svc.keys.export_public([charlie])
        imp._show_preview(svc.preview_import(imp.data))
        imp.show()
        shot("12-import-preview", imp)
        imp.close()

        kg = KeyGenDialog(ctx, win)
        kg.name.setText("Example Person")
        kg.email.setText("person@example.invalid")
        kg.show()
        shot("13-keygen", kg)
        kg.close()
        kc = KeyCreatedDialog(ctx, svc.keys.get(alice), win)
        kc.show()
        shot("14-key-created", kc)
        kc.close()

        win.navigate("Activity")
        shot("15-activity")
        win.navigate("Settings")
        shot("16-settings")
    except Exception:
        (out / "screenshot-error.txt").write_text(traceback.format_exc())
    finally:
        (out / "screenshots.json").write_text(json.dumps(log, indent=1))
        app.quit()
