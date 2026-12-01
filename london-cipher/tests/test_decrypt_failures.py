"""Failure handling for decryption: corrupted ciphertext, wrong key, wrong
passphrase, cancellation.  Large inputs exercise the GPGME 1.18 stall that
the supervised worker must contain (see core/isolation.py)."""

import os
import time

import pytest

from london_cipher.core.errors import (
    BadPassphrase,
    DecryptionFailed,
    IntegrityFailure,
    InputRejected,
    NoSecretKey,
    OperationCancelled,
)
from london_cipher.core.fileout import leftover_temp_files


def _encrypt_to_bob(alice, bob, workdir, size, name="data.bin"):
    src = workdir / name
    with open(src, "wb") as f:
        remaining = size
        while remaining:
            n = min(remaining, 4 * 1024 * 1024)
            f.write(os.urandom(n))
            remaining -= n
    out = workdir / "enc"
    out.mkdir(exist_ok=True)
    rep = alice.service.encrypt_file(src, out, [bob.fingerprint])
    return src, rep.output_path


@pytest.mark.parametrize("size", [50_000, 12 * 1024 * 1024])
def test_corrupted_ciphertext_is_rejected_without_output(connected, workdir, size):
    alice, bob, _ = connected
    src, ct = _encrypt_to_bob(alice, bob, workdir, size)
    data = bytearray(open(ct, "rb").read())
    data[len(data) // 2] ^= 0x01
    bad = workdir / "corrupt.bin.gpg"
    bad.write_bytes(bytes(data))
    out = workdir / "dec"
    out.mkdir()
    t = time.monotonic()
    # Small inputs: GPGME returns and the failure is classified as an integrity
    # failure.  Large inputs: GPGME 1.18 stalls after gpg exits, the worker is
    # terminated and a (less specific) DecryptionFailed is reported.
    with pytest.raises(DecryptionFailed) as info:
        bob.service.decrypt_file(bad, out, callbacks=bob.cb())
    if size < 1_000_000:
        assert isinstance(info.value, IntegrityFailure)
    assert time.monotonic() - t < 30, "decryption failure must not hang"
    assert list(out.iterdir()) == [], "no plaintext (partial or otherwise) may remain"


def test_truncated_ciphertext(connected, workdir):
    alice, bob, _ = connected
    _, ct = _encrypt_to_bob(alice, bob, workdir, 200_000)
    data = open(ct, "rb").read()
    bad = workdir / "trunc.gpg"
    bad.write_bytes(data[: len(data) - 100])
    out = workdir / "dec"
    out.mkdir()
    with pytest.raises((IntegrityFailure, InputRejected)):
        bob.service.decrypt_file(bad, out, callbacks=bob.cb())
    assert list(out.iterdir()) == []


@pytest.mark.parametrize("size", [10_000, 12 * 1024 * 1024])
def test_charlie_cannot_decrypt(connected, workdir, size):
    alice, bob, charlie = connected
    _, ct = _encrypt_to_bob(alice, bob, workdir, size)
    out = workdir / "charlie"
    out.mkdir()
    t = time.monotonic()
    with pytest.raises(NoSecretKey):
        charlie.service.decrypt_file(ct, out, callbacks=charlie.cb())
    assert time.monotonic() - t < 30
    assert list(out.iterdir()) == []


def test_not_openpgp_data(bob, workdir):
    junk = workdir / "junk.gpg"
    junk.write_bytes(b"this is not an OpenPGP message\n" * 10)
    out = workdir / "o"
    out.mkdir()
    with pytest.raises((InputRejected, IntegrityFailure)):
        bob.service.decrypt_file(junk, out, callbacks=bob.cb())
    assert list(out.iterdir()) == []


def test_wrong_passphrase(connected, workdir):
    alice, bob, _ = connected
    bob.service.forget_passphrases()
    _, ct = _encrypt_to_bob(alice, bob, workdir, 1000)
    out = workdir / "o"
    out.mkdir()
    calls = []

    def wrong(req):
        calls.append(req)
        return "definitely-not-the-passphrase"

    from london_cipher.core.isolation import Callbacks
    with pytest.raises(BadPassphrase):
        bob.service.decrypt_file(ct, out, callbacks=Callbacks(passphrase=wrong))
    assert calls, "the passphrase must be requested through the callback"
    assert list(out.iterdir()) == []


def test_passphrase_prompt_cancelled(connected, workdir):
    alice, bob, _ = connected
    bob.service.forget_passphrases()
    _, ct = _encrypt_to_bob(alice, bob, workdir, 1000)
    out = workdir / "o"
    out.mkdir()
    from london_cipher.core.isolation import Callbacks
    with pytest.raises(OperationCancelled):
        bob.service.decrypt_file(ct, out, callbacks=Callbacks(passphrase=lambda r: None))
    assert list(out.iterdir()) == []


@pytest.mark.slow
def test_cancel_large_encryption_cleans_up(connected, workdir):
    import threading
    from london_cipher.core.isolation import Callbacks
    alice, bob, _ = connected
    src = workdir / "large.bin"
    with open(src, "wb") as f:  # sparse-free 256 MiB
        chunk = os.urandom(1024 * 1024)
        for _ in range(256):
            f.write(chunk)
    out = workdir / "out"
    out.mkdir()
    cancel = threading.Event()
    seen = []

    def progress(done, total, phase):
        seen.append((done, total))
        if done > 20 * 1024 * 1024:
            cancel.set()

    t = time.monotonic()
    with pytest.raises(OperationCancelled):
        alice.service.encrypt_file(src, out, [bob.fingerprint], callbacks=Callbacks(progress=progress, cancel_event=cancel))
    assert time.monotonic() - t < 60
    assert seen and all(total == 256 * 1024 * 1024 for _, total in seen)
    assert list(out.iterdir()) == [], "cancelled output and temp files must be removed"
    assert leftover_temp_files(out) == []
