"""Key generation profiles, import preview/import safety and key lifecycle."""

import os
import subprocess
import time

import pytest

from conftest import destroy, make_person
from london_cipher.core.errors import InputRejected, KeyNotFound, OutputError, PolicyViolation
from london_cipher.core.models import KEY_PROFILES, KeyGenSpec
from london_cipher.core.keys import KeyManager


def _features(person, fpr):
    out = subprocess.run(["gpg", "--homedir", str(person.service.home), "--batch", "--edit-key", fpr, "showpref", "quit"],
                         capture_output=True, text=True)
    out = out.stdout + out.stderr  # gpg writes the listing to stderr when not on a terminal
    return [l.strip() for l in out.splitlines() if "Features" in l]


def test_generated_key_structure(alice):
    k = alice.service.keys.get(alice.fingerprint)
    assert len(k.fingerprint) == 40 and k.has_secret
    primary, sign, enc = k.subkeys
    assert primary.is_primary and primary.capabilities == "C"
    assert sign.capabilities == "S" and not sign.is_primary
    assert enc.capabilities == "E"
    assert primary.algorithm == "ed25519" and enc.algorithm == "cv25519"
    assert k.expires > time.time()
    # GnuPG stored a revocation certificate automatically
    p = alice.service.keys.revocation_certificate_path(alice.fingerprint)
    assert p and p.read_bytes().count(b":-----BEGIN PGP PUBLIC KEY BLOCK-----") == 1
    # Never uploaded / no ownertrust change beyond GnuPG's own key generation default
    assert k.owner_trust == "ultimate"  # GnuPG marks own generated keys ultimately trusted


def test_interop_profile_drops_ocb_feature():
    p = make_person("Pat", "pat@example.invalid", profile="curve25519-interop")
    try:
        feats = _features(p, p.fingerprint)
        assert feats and "MDC" in feats[0] and "AEAD" not in feats[0]
    finally:
        destroy(p)


def test_default_profile_advertises_ocb(alice):
    feats = _features(alice, alice.fingerprint)
    assert "AEAD" in feats[0]


@pytest.mark.slow
def test_rsa_profile():
    p = make_person("Rosa", "rosa@example.invalid", profile="rsa3072")
    try:
        k = p.service.keys.get(p.fingerprint)
        assert [s.algorithm for s in k.subkeys] == ["rsa3072"] * 3
        assert [s.capabilities for s in k.subkeys] == ["C", "S", "E"]
    finally:
        destroy(p)


def test_spec_validation():
    for bad in (KeyGenSpec(name=""), KeyGenSpec(name="A <b>"), KeyGenSpec(name="A", email="not-an-email"),
                KeyGenSpec(name="A", profile="strongest-ever"), KeyGenSpec(name="A", comment="x)")):
        with pytest.raises(InputRejected):
            KeyManager.validate_spec(bad)
    assert set(KEY_PROFILES) == {"gnupg-default", "curve25519-interop", "rsa3072", "rsa4096"}


def test_import_preview_does_not_import(alice, charlie):
    before = {k.fingerprint for k in charlie.service.keys.list_keys()}
    data = alice.public_key()
    pv = charlie.service.preview_import(data)
    assert pv.keys[0].fingerprint == alice.fingerprint
    assert pv.keys[0].uids[0].email == "alice@example.invalid"
    assert {s.capabilities for s in pv.keys[0].subkeys} == {"C", "S", "E"}
    after = {k.fingerprint for k in charlie.service.keys.list_keys()}
    assert before == after


def test_import_requires_matching_review(alice, bob, charlie):
    data = alice.public_key()
    with pytest.raises(InputRejected):
        charlie.service.import_keys(data, [bob.fingerprint])


def test_secret_key_presence_flagged(alice, workdir):
    secret = alice.service.keys.export_secret(alice.fingerprint, alice.channel())
    assert b"PRIVATE KEY BLOCK" in secret
    from conftest import short_tmpdir
    from london_cipher.core.service import CipherService
    import shutil
    home = short_tmpdir("lc-imp-")
    try:
        svc = CipherService(home / "g")
        pv = svc.preview_import(secret)
        assert pv.contains_secret and any("SECRET" in w for w in pv.warnings)
        out = svc.import_keys(secret, [alice.fingerprint], callbacks=alice.cb())
        assert out.secret_imported == 1
        imported = svc.keys.get(alice.fingerprint)
        assert imported.has_secret
        assert imported.owner_trust in ("unknown", "undefined")  # import never grants trust
        svc.shutdown()
    finally:
        shutil.rmtree(home, ignore_errors=True)


@pytest.mark.parametrize("payload", [
    b"",
    b"hello world",
    b"-----BEGIN PGP MESSAGE-----\n\nhQ==\n-----END PGP MESSAGE-----\n",
    b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nAAAAAAAAAAAAAAAA\n-----END PGP PUBLIC KEY BLOCK-----\n",
    bytes([0x99, 0x00, 0x05]) + os.urandom(64),
])
def test_malformed_key_data(bob, payload):
    with pytest.raises(InputRejected):
        bob.service.preview_import(payload)


def test_key_data_size_limit(bob):
    from london_cipher.core.ops import KEY_IMPORT_LIMIT
    big = b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n" + b"A" * (KEY_IMPORT_LIMIT + 10)
    with pytest.raises(InputRejected):
        bob.service.preview_import(big)


def test_multiple_keys_same_email_never_auto_selected(connected):
    from conftest import exchange
    alice, bob, _ = connected
    impostor = make_person("Bob Impostor", "bob@example.invalid")
    try:
        exchange(alice, impostor)
        keys = alice.service.keys.keys_for_email("bob@example.invalid")
        assert len(keys) >= 2  # both are returned; the app never picks one silently
        review = alice.service.review_recipients([impostor.fingerprint])[0]
        assert any("claim the same e-mail" in w for w in review.assessment.warnings)
    finally:
        alice.service.delete_key(impostor.fingerprint, include_secret=False)
        destroy(impostor)


def test_change_expiry(bob):
    new = bob.service.keys.set_expiry(bob.fingerprint, 400 * 24 * 3600, channel=bob.channel())
    assert all(abs(s.expires - (time.time() + 400 * 86400)) < 120 for s in new.subkeys)
    never = bob.service.keys.set_expiry(bob.fingerprint, 0, channel=bob.channel())
    assert all(s.expires == 0 for s in never.subkeys)
    bob.service.keys.set_expiry(bob.fingerprint, 365 * 24 * 3600, channel=bob.channel())


def test_export_secret_needs_confirmation_and_never_overwrites(alice, workdir):
    dest = workdir / "alice-secret.asc"
    with pytest.raises(PolicyViolation):
        alice.service.export_secret_to(alice.fingerprint, dest, confirmed=False)
    p = alice.service.export_secret_to(alice.fingerprint, dest, confirmed=True, channel=alice.channel())
    assert p.read_bytes().startswith(b"-----BEGIN PGP PRIVATE KEY BLOCK-----")
    assert oct(os.stat(p).st_mode & 0o777) == "0o600"
    with pytest.raises(OutputError):
        alice.service.export_secret_to(alice.fingerprint, dest, confirmed=True, channel=alice.channel())
    sync = workdir / "Dropbox"
    sync.mkdir()
    with pytest.raises(PolicyViolation):
        alice.service.export_secret_to(alice.fingerprint, sync / "k.asc", confirmed=True)


def test_delete_key_local_only():
    p = make_person("Temp", "temp@example.invalid")
    try:
        with pytest.raises(PolicyViolation):
            p.service.delete_key(p.fingerprint, include_secret=False)
        p.service.delete_key(p.fingerprint, include_secret=True)
        with pytest.raises(KeyNotFound):
            p.service.keys.get(p.fingerprint)
    finally:
        destroy(p)


def test_revoke_own_key_with_stored_certificate():
    p = make_person("Rev", "rev@example.invalid")
    try:
        cert = p.service.keys.revocation_certificate_path(p.fingerprint).read_bytes()
        p.service.apply_revocation(p.fingerprint, cert, guard_strip_confirmed=True)
        k = p.service.keys.get(p.fingerprint)
        assert k.revoked and "REVOKED" in k.status_labels
        with pytest.raises(PolicyViolation):
            p.service.keys.set_expiry(p.fingerprint, 86400, channel=p.channel())
    finally:
        destroy(p)


def test_revocation_for_other_key_rejected(alice, bob):
    cert = bob.service.keys.revocation_certificate_path(bob.fingerprint).read_bytes()
    from conftest import exchange
    exchange(alice, bob)
    with pytest.raises(InputRejected):
        alice.service.apply_revocation(alice.fingerprint, cert, guard_strip_confirmed=True)
    assert not alice.service.keys.get(alice.fingerprint).revoked
