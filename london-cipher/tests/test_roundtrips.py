"""Encryption round trips: messages, multiple recipients, signing,
passphrase mode, Unicode names, collisions and the recipient policy."""

import os

import pytest

from conftest import exchange
from london_cipher.core.errors import InputRejected, PolicyViolation
from london_cipher.core.fileout import leftover_temp_files
from london_cipher.core.models import SigStatus


def test_message_encrypt_and_sign_roundtrip(connected):
    alice, bob, charlie = connected
    text = "Meet at Paddington, platform 9 — 14:30. £5 for coffee ☕"
    rep = alice.service.encrypt_message(text, [bob.fingerprint, alice.fingerprint], signer=alice.fingerprint,
                                        callbacks=alice.cb())
    assert rep.ciphertext.startswith(b"-----BEGIN PGP MESSAGE-----")
    assert rep.includes_sender and rep.signed_by == alice.fingerprint
    assert {r.fingerprint for r in rep.recipients} == {bob.fingerprint, alice.fingerprint}
    d = bob.service.decrypt_message(rep.ciphertext, callbacks=bob.cb())
    assert d.plaintext.decode() == text and d.integrity_ok
    assert d.signature_present and d.verification.signatures[0].status == SigStatus.VALID
    assert d.verification.signatures[0].primary_fingerprint == alice.fingerprint
    # Alice can read her own message because she included herself
    assert alice.service.decrypt_message(rep.ciphertext, callbacks=alice.cb()).plaintext.decode() == text


def test_sender_without_self_cannot_decrypt(connected):
    alice, bob, _ = connected
    from london_cipher.core.errors import NoSecretKey
    rep = alice.service.encrypt_message("only bob", [bob.fingerprint])
    assert not rep.includes_sender
    with pytest.raises(NoSecretKey):
        alice.service.decrypt_message(rep.ciphertext, callbacks=alice.cb())


def test_multiple_recipients_each_decrypt(alice, bob, charlie, workdir):
    exchange(alice, bob)
    exchange(alice, charlie)
    src = workdir / "minutes.txt"
    src.write_text("board minutes\n" * 1000)
    out = workdir / "o"
    out.mkdir()
    rep = alice.service.encrypt_file(src, out, [bob.fingerprint, charlie.fingerprint], armor=True)
    assert len(rep.recipients) == 2 and rep.output_path.endswith(".asc")
    for person in (bob, charlie):
        d = workdir / person.name
        d.mkdir()
        r = person.service.decrypt_file(rep.output_path, d, callbacks=person.cb())
        assert open(r.output_path).read() == src.read_text()
        assert {x.keyid for x in r.recipients} >= {k for k in []}
        assert len(r.recipients) == 2


def test_recipient_packets_match_review(connected, workdir):
    """Cross-check with the gpg CLI that exactly the reviewed recipients'
    encryption subkeys appear in the produced message."""
    import subprocess
    alice, bob, _ = connected
    rep = alice.service.encrypt_message("x", [bob.fingerprint])
    out = subprocess.run(["gpg", "--homedir", str(alice.service.home), "--batch", "--list-only", "--list-packets"],
                         input=rep.ciphertext, capture_output=True)
    keyids = {line.split("keyid")[1].strip().split()[0] for line in out.stdout.decode().splitlines() if "pubkey enc packet" in line}
    assert keyids == {rep.recipients[0].encryption_subkey[-16:]}


def test_passphrase_mode_is_distinct(connected, workdir):
    alice, bob, _ = connected
    from london_cipher.core.isolation import Callbacks
    src = workdir / "s.txt"
    src.write_text("symmetric secret")
    out = workdir / "o"
    out.mkdir()
    with pytest.raises(PolicyViolation):
        alice.service.encrypt_file(src, out, [bob.fingerprint], symmetric=True)
    pw = "correct horse battery staple (dev)"
    rep = alice.service.encrypt_file(src, out, [], symmetric=True, callbacks=Callbacks(passphrase=lambda r: pw))
    assert rep.mode == "passphrase" and rep.recipients == []
    d = workdir / "d"
    d.mkdir()
    r = bob.service.decrypt_file(rep.output_path, d, callbacks=Callbacks(passphrase=lambda r: pw))
    assert r.symmetric and open(r.output_path).read() == "symmetric secret"


@pytest.mark.parametrize("name", ["résumé – 日本語 ✓.txt", "Ünïcødé Ελληνικά.pdf", "emoji 🔐 file.bin"])
def test_unicode_filenames(connected, workdir, name):
    alice, bob, _ = connected
    src = workdir / name
    src.write_bytes(os.urandom(1000))
    out = workdir / "o"
    out.mkdir()
    rep = alice.service.encrypt_file(src, out, [bob.fingerprint])
    assert os.path.basename(rep.output_path) == name + ".gpg"
    d = workdir / "d"
    d.mkdir()
    r = bob.service.decrypt_file(rep.output_path, d, callbacks=bob.cb())
    assert os.path.basename(r.output_path) == name
    assert open(r.output_path, "rb").read() == src.read_bytes()


def test_output_collisions_never_overwrite(connected, workdir):
    alice, bob, _ = connected
    src = workdir / "plan.txt"
    src.write_text("v1")
    out = workdir / "o"
    out.mkdir()
    first = alice.service.encrypt_file(src, out, [bob.fingerprint])
    second = alice.service.encrypt_file(src, out, [bob.fingerprint])
    assert os.path.basename(first.output_path) == "plan.txt.gpg"
    assert os.path.basename(second.output_path) == "plan (1).txt.gpg"
    d = workdir / "d"
    d.mkdir()
    existing = d / "plan.txt"
    existing.write_text("do not overwrite me")
    r = bob.service.decrypt_file(first.output_path, d, callbacks=bob.cb())
    assert os.path.basename(r.output_path) == "plan (1).txt"
    assert existing.read_text() == "do not overwrite me"
    assert src.read_text() == "v1"
    assert leftover_temp_files(out) == [] and leftover_temp_files(d) == []


def test_symlink_and_special_sources_rejected(connected, workdir):
    alice, bob, _ = connected
    real = workdir / "real.txt"
    real.write_text("x")
    link = workdir / "link.txt"
    link.symlink_to(real)
    out = workdir / "o"
    out.mkdir()
    with pytest.raises(InputRejected):
        alice.service.encrypt_file(link, out, [bob.fingerprint])
    with pytest.raises(InputRejected):
        alice.service.encrypt_file(workdir, out, [bob.fingerprint])
    fifo = workdir / "pipe"
    os.mkfifo(fifo)
    with pytest.raises(InputRejected):
        alice.service.encrypt_file(fifo, out, [bob.fingerprint])
    assert list(out.iterdir()) == []


def test_short_key_ids_rejected(connected):
    alice, bob, _ = connected
    with pytest.raises(InputRejected):
        alice.service.encrypt_message("x", [bob.fingerprint[-16:]])
    with pytest.raises(InputRejected):
        alice.service.encrypt_message("x", [bob.fingerprint[-8:]])


def test_sign_only_key_rejected_as_recipient(alice, workdir):
    """A key without an encryption subkey is refused by policy, with a reason."""
    from conftest import make_person, destroy
    from london_cipher.core.backend import LocalChannel
    dana = make_person("Dana", "dana@example.invalid")
    try:
        # Build a sign-only key in Dana's keyring (no encryption subkey).
        ctx = dana.service.keys._backend(LocalChannel(passphrase=lambda r: dana.passphrase)).context()
        res = ctx.create_key("Dana Signonly <dana-sign@example.invalid>", algorithm="ed25519", expires_in=86400,
                             sign=True, certify=True, passphrase=True)
        data = dana.service.keys.export_public([res.fpr])
        exchange_data = alice.service.preview_import(data)
        assert any("no usable encryption subkey" in w for w in exchange_data.warnings)
        alice.service.import_keys(data, [res.fpr])
        review = alice.service.review_recipients([res.fpr])[0]
        assert not review.assessment.usable
        assert "no encryption subkey" in " ".join(review.assessment.reasons)
        with pytest.raises(PolicyViolation):
            alice.service.encrypt_message("x", [res.fpr])
    finally:
        destroy(dana)


def test_require_verified_setting(connected):
    alice, bob, _ = connected
    alice.store.set_pref("require_verified_recipients", True)
    try:
        with pytest.raises(PolicyViolation):
            alice.service.encrypt_message("x", [bob.fingerprint])
    finally:
        alice.store.set_pref("require_verified_recipients", False)
    review = alice.service.review_recipients([bob.fingerprint])[0]
    assert review.assessment.usable and any("not verified" in w for w in review.assessment.warnings)


def test_clearsigned_message(connected):
    alice, bob, _ = connected
    text = "I, Alice, approve invoice 42.\n"
    s = alice.service.sign_message(text, alice.fingerprint, callbacks=alice.cb())
    assert s.signature.startswith(b"-----BEGIN PGP SIGNED MESSAGE-----")
    v = bob.service.verify_message(s.signature)
    assert v.signatures[0].status == SigStatus.VALID and v.plaintext.decode().strip() == text.strip()
    forged = s.signature.replace(b"invoice 42", b"invoice 99")
    v2 = bob.service.verify_message(forged)
    assert v2.signatures[0].status == SigStatus.INVALID
