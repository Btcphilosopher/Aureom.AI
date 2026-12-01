"""Backup + restore round trip, folder archives and safe extraction,
metadata store and redaction."""

import io
import json
import logging
import os
import sqlite3
import tarfile

import pytest

from london_cipher.core import archive
from london_cipher.core.errors import InputRejected
from london_cipher.core.isolation import Callbacks
from london_cipher.core.models import IdentityState
from london_cipher.core.redact import RedactingFilter, redact


def test_backup_and_restore_roundtrip(connected, workdir):
    alice, bob, _ = connected
    cid = alice.store.add_contact("Bob")
    alice.store.link_key(cid, bob.fingerprint)
    request_cleanup = lambda: alice.store.delete_contact(cid)  # noqa: E731
    res = alice.service.create_backup(alice.fingerprint, workdir, confirmed=True, channel=alice.channel(),
                                      callbacks=alice.cb())
    names = {i["file"] for i in res["items"]}
    assert any(n.endswith("-SECRET.asc") for n in names)
    assert any(n.endswith("-public.asc") for n in names)
    assert any(n.endswith("-revocation.rev") for n in names)
    assert "contacts.json.asc" in names
    folder = res["folder"]
    readme = open(os.path.join(folder, "README.txt")).read()
    assert "not secure erasure" in readme and alice.fingerprint in readme
    secret = [os.path.join(folder, n) for n in names if n.endswith("-SECRET.asc")][0]
    assert oct(os.stat(secret).st_mode & 0o777) == "0o600"
    report = alice.service.verify_backup(secret, expected_fingerprint=alice.fingerprint, callbacks=alice.cb())
    assert report.ok, report.checks
    assert [c.name for c in report.checks][:2] == ["Import into temporary keyring",
                                                   "Fingerprint matches the key that was backed up"]
    # Contacts backup is OpenPGP-encrypted to Alice and decrypts to the export
    d = alice.service.decrypt_message(open(os.path.join(folder, "contacts.json.asc"), "rb").read(), callbacks=alice.cb())
    assert json.loads(d.plaintext)["contacts"][0]["keys"][0]["fingerprint"] == bob.fingerprint
    # wrong passphrase -> the restore test reports the failing check
    bad = alice.service.verify_backup(secret, callbacks=Callbacks(passphrase=lambda r: "wrong"))
    assert not bad.ok
    assert any("passphrase" in c.detail.lower() and not c.ok for c in bad.checks)
    request_cleanup()


def test_folder_archive_roundtrip_and_extraction(connected, workdir):
    alice, bob, _ = connected
    folder = workdir / "Project Ünïcode"
    (folder / "sub" / "deeper").mkdir(parents=True)
    (folder / "a.txt").write_text("alpha")
    (folder / "sub" / "b.bin").write_bytes(os.urandom(70_000))
    (folder / "sub" / "deeper" / "c.md").write_text("# c")
    (folder / "link").symlink_to(folder / "a.txt")
    out = workdir / "out"
    out.mkdir()
    rep = alice.service.encrypt_folder(folder, out, [bob.fingerprint])
    assert rep.archive_manifest["file_count"] == 3
    assert ("link", "symbolic link") in [tuple(x) for x in rep.archive_manifest["skipped"]]
    dec = workdir / "dec"
    dec.mkdir()
    d = bob.service.decrypt_file(rep.output_path, dec, callbacks=bob.cb())
    assert d.looks_like_archive and d.output_path.endswith(".tar")
    # Nothing extracted automatically
    assert sorted(p.name for p in dec.iterdir()) == [os.path.basename(d.output_path)]
    insp = archive.inspect_archive(d.output_path)
    assert insp.safe and insp.total_bytes == 5 + 70_000 + 3
    dest = archive.extract_archive(d.output_path, dec)
    root = dest / "Project Ünïcode"
    assert (root / "a.txt").read_text() == "alpha"
    assert (root / "sub" / "b.bin").read_bytes() == (folder / "sub" / "b.bin").read_bytes()
    assert not (root / "link").exists()
    # tar headers carry no owner names
    with tarfile.open(d.output_path) as t:
        assert all(m.uname == "" and m.uid == 0 for m in t.getmembers())


def _evil_tar(path, members):
    with tarfile.open(path, "w") as t:
        for name, kind in members:
            ti = tarfile.TarInfo(name)
            if kind == "sym":
                ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
                t.addfile(ti)
            elif kind == "fifo":
                ti.type = tarfile.FIFOTYPE
                t.addfile(ti)
            else:
                data = b"x"
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))


@pytest.mark.parametrize("members", [
    [("../escape.txt", "file")],
    [("/abs/path.txt", "file")],
    [("ok/../../x", "file")],
    [("link", "sym")],
    [("pipe", "fifo")],
])
def test_malicious_archives_refused(workdir, members):
    p = workdir / "evil.tar"
    _evil_tar(p, members)
    insp = archive.inspect_archive(p)
    assert not insp.safe
    with pytest.raises(InputRejected):
        archive.extract_archive(p, workdir)
    assert not (workdir.parent / "escape.txt").exists()


def test_archive_entry_limit(workdir):
    p = workdir / "many.tar"
    _evil_tar(p, [(f"f{i}", "file") for i in range(30)])
    limits = archive.ArchiveLimits(max_entries=10)
    assert not archive.inspect_archive(p, limits).safe
    with pytest.raises(InputRejected):
        archive.extract_archive(p, workdir, limits)


def test_store_never_holds_secrets(connected, workdir):
    alice, bob, _ = connected
    # Run operations that request passphrases, then scan every byte we persisted.
    alice.service.encrypt_message("x", [bob.fingerprint], signer=alice.fingerprint, callbacks=alice.cb())
    db_bytes = open(alice.store.path, "rb").read()
    assert alice.passphrase.encode() not in db_bytes
    with pytest.raises(InputRejected):
        alice.store.set_pref("last_passphrase", "x")
    cols = {r[1] for t in ("preferences", "contacts", "contact_keys", "activity")
            for r in sqlite3.connect(alice.store.path).execute(f"PRAGMA table_info({t})")}
    assert not any(w in c for c in cols for w in ("pass", "secret", "private"))
    assert oct(os.stat(alice.store.path).st_mode & 0o777) == "0o600"
    assert alice.store.activity()[0][1] == "encrypt-message"


def test_contact_states_and_validation(bob, alice):
    cid = bob.store.add_contact("Alice A.")
    try:
        bob.store.link_key(cid, alice.fingerprint)
        assert bob.store.stored_state(alice.fingerprint) == IdentityState.UNVERIFIED
        bob.store.set_key_state(cid, alice.fingerprint, IdentityState.LOCALLY_APPROVED, "approved")
        assert bob.store.stored_state(alice.fingerprint) == IdentityState.LOCALLY_APPROVED
        with pytest.raises(InputRejected):
            bob.store.set_key_state(cid, alice.fingerprint, IdentityState.REVOKED)
        with pytest.raises(InputRejected):
            bob.store.link_key(cid, alice.fingerprint[-16:])
    finally:
        bob.store.delete_contact(cid)
    assert bob.store.stored_state(alice.fingerprint) == IdentityState.UNVERIFIED


def test_redaction():
    armored = "-----BEGIN PGP PRIVATE KEY BLOCK-----\n\nlQdGBF...\n-----END PGP PRIVATE KEY BLOCK-----"
    text = (f"gpg: error for \"Alice <alice@example.org>\" passphrase=hunter2 key {'A' * 40} "
            f"in {os.path.expanduser('~')}/secret.txt {armored}")
    r = redact(text)
    assert "hunter2" not in r and "alice@example.org" not in r and "lQdGBF" not in r
    assert "A" * 40 not in r and "…AAAAAAAA" in r
    assert os.path.expanduser("~") + "/" not in r
    assert "AAAA" * 10 in redact("fpr " + "A" * 40, keep_fingerprints=True)


def test_logging_filter_redacts(caplog):
    logger = logging.getLogger("london_cipher.test")
    handler = logging.StreamHandler(io.StringIO())
    handler.addFilter(RedactingFilter())
    logger.addHandler(handler)
    try:
        logger.error("decrypt failed for %s with passphrase=%s", "bob@example.org", "s3cret")
        out = handler.stream.getvalue()
        assert "s3cret" not in out and "bob@example.org" not in out
    finally:
        logger.removeHandler(handler)
