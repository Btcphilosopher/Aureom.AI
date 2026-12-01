"""Detached signatures, verification outcomes and the separation between
cryptographic validity and identity verification."""

import time

import pytest

from conftest import exchange, make_person, destroy
from london_cipher.core.models import IdentityState, SigStatus


@pytest.fixture
def signed_file(connected, workdir):
    alice, bob, _ = connected
    f = workdir / "contract.pdf"
    f.write_bytes(b"%PDF-1.7 fake\n" + bytes(range(256)) * 400)
    out = workdir / "sig"
    out.mkdir()
    rep = alice.service.sign_file(f, out, alice.fingerprint, armor=True, callbacks=alice.cb())
    return f, rep


def test_sign_and_verify_valid_but_identity_unverified(connected, signed_file):
    alice, bob, _ = connected
    f, srep = signed_file
    assert srep.signer_fingerprint == alice.fingerprint and srep.mode == "detached"
    v = bob.service.verify_detached(f, srep.output_path)
    assert len(v.signatures) == 1
    s = v.signatures[0]
    assert s.status == SigStatus.VALID
    assert s.primary_fingerprint == alice.fingerprint
    assert s.fingerprint != alice.fingerprint  # signed by the signing *subkey*
    assert s.created > 0
    # Cryptographically valid does NOT mean the identity is verified
    assert s.identity_state == IdentityState.UNVERIFIED
    assert "Alice" in (s.claimed_identity or "")


def test_identity_state_after_fingerprint_check(connected, signed_file):
    alice, bob, _ = connected
    f, srep = signed_file
    cid = bob.store.add_contact("Alice (met in person)")
    bob.store.link_key(cid, alice.fingerprint)
    try:
        bob.store.set_key_state(cid, alice.fingerprint, IdentityState.FINGERPRINT_CHECKED, "read aloud on a call")
        v = bob.service.verify_detached(f, srep.output_path)
        assert v.signatures[0].status == SigStatus.VALID
        assert v.signatures[0].identity_state == IdentityState.FINGERPRINT_CHECKED
        assert "Alice (met in person)" in v.signatures[0].identity_note
        # GnuPG trust model untouched: validity still unknown
        assert v.signatures[0].gnupg_validity in ("unknown", "undefined")
    finally:
        bob.store.delete_contact(cid)


def test_modified_file_fails_verification(connected, signed_file, workdir):
    alice, bob, _ = connected
    f, srep = signed_file
    data = bytearray(f.read_bytes())
    data[100] ^= 0x20
    tampered = workdir / "contract-tampered.pdf"
    tampered.write_bytes(bytes(data))
    v = bob.service.verify_detached(tampered, srep.output_path)
    assert v.signatures[0].status == SigStatus.INVALID
    assert not v.signatures[0].cryptographically_good


def test_missing_public_key(connected, signed_file, workdir):
    alice, bob, charlie = connected
    # Bob signs; Charlie does not have Bob's key
    f = workdir / "note.txt"
    f.write_text("from bob")
    out = workdir / "s2"
    out.mkdir()
    rep = bob.service.sign_file(f, out, bob.fingerprint, callbacks=bob.cb())
    v = charlie.service.verify_detached(f, rep.output_path)
    assert v.signatures[0].status == SigStatus.MISSING_KEY
    assert v.signatures[0].primary_fingerprint is None


def test_signature_file_with_no_signature(bob, workdir):
    f = workdir / "a.txt"
    f.write_text("x")
    s = workdir / "a.txt.sig"
    s.write_bytes(b"not a signature")
    from london_cipher.core.errors import InputRejected, BackendError
    try:
        v = bob.service.verify_detached(f, s)
    except (InputRejected, BackendError):
        return
    assert not v.signatures and not v.complete


def test_expired_and_revoked_signing_keys(bob, workdir):
    dave = make_person("Dave", "dave@example.invalid", expires=12)
    erin = make_person("Erin", "erin@example.invalid")
    try:
        f = workdir / "doc.txt"
        f.write_text("signed while valid")
        out = workdir / "s"
        out.mkdir()
        sig_dave = dave.service.sign_file(f, out, dave.fingerprint, callbacks=dave.cb())
        sig_erin = erin.service.sign_file(f, out, erin.fingerprint, callbacks=erin.cb())
        exchange(bob, dave)
        exchange(bob, erin)
        # Erin revokes her key using the certificate GnuPG created at generation,
        # then publishes it; Bob applies the revocation certificate.
        cert = erin.service.keys.revocation_certificate_path(erin.fingerprint).read_bytes()
        from london_cipher.core.errors import PolicyViolation
        with pytest.raises(PolicyViolation):
            bob.service.apply_revocation(erin.fingerprint, cert, guard_strip_confirmed=False)
        bob.service.apply_revocation(erin.fingerprint, cert, guard_strip_confirmed=True)
        assert bob.service.keys.get(erin.fingerprint).revoked
        v = bob.service.verify_detached(f, sig_erin.output_path)
        assert v.signatures[0].status == SigStatus.REVOKED_KEY
        assert v.signatures[0].identity_state == IdentityState.REVOKED
        # Wait for Dave's key to expire
        time.sleep(max(0, dave.service.keys.get(dave.fingerprint).expires - time.time()) + 2)
        v = bob.service.verify_detached(f, sig_dave.output_path)
        assert v.signatures[0].status == SigStatus.EXPIRED_KEY
        assert v.signatures[0].identity_state == IdentityState.EXPIRED
        # Neither key may be used as a recipient any more
        reviews = bob.service.review_recipients([dave.fingerprint, erin.fingerprint])
        assert not reviews[0].assessment.usable and "expired" in " ".join(reviews[0].assessment.reasons)
        assert not reviews[1].assessment.usable and "revoked" in " ".join(reviews[1].assessment.reasons)
        with pytest.raises(PolicyViolation):
            bob.service.encrypt_message("hi", [erin.fingerprint])
    finally:
        destroy(dave)
        destroy(erin)


class _Sig:
    def __init__(self, status=0, summary=0, wrong=False):
        self.status, self.summary, self.wrong_key_usage = status, summary, wrong


def test_classification_table():
    import gpg
    from gpg import constants as C, errors as E
    from london_cipher.core.ops import classify_signature

    def code(c):  # GPGME error values carry the GPG_ERR_SOURCE_GPGME source
        return gpg.errors.GPGMEError.fromSyserror().error if False else (7 << 24) | c

    assert classify_signature(_Sig(0, C.sigsum.GREEN)) == SigStatus.VALID
    assert classify_signature(_Sig(0, 0)) == SigStatus.VALID
    assert classify_signature(_Sig(code(E.BAD_SIGNATURE), C.sigsum.RED)) == SigStatus.INVALID
    assert classify_signature(_Sig(code(E.NO_PUBKEY), C.sigsum.KEY_MISSING)) == SigStatus.MISSING_KEY
    assert classify_signature(_Sig(code(E.UNSUPPORTED_ALGORITHM))) == SigStatus.UNSUPPORTED_ALGORITHM
    assert classify_signature(_Sig(code(E.DIGEST_ALGO))) == SigStatus.UNSUPPORTED_ALGORITHM
    assert classify_signature(_Sig(0, C.sigsum.KEY_EXPIRED)) == SigStatus.EXPIRED_KEY
    assert classify_signature(_Sig(code(E.KEY_EXPIRED))) == SigStatus.EXPIRED_KEY
    assert classify_signature(_Sig(0, C.sigsum.KEY_REVOKED)) == SigStatus.REVOKED_KEY
    assert classify_signature(_Sig(code(E.CERT_REVOKED))) == SigStatus.REVOKED_KEY
    assert classify_signature(_Sig(code(E.SIG_EXPIRED))) == SigStatus.EXPIRED_SIGNATURE
    assert classify_signature(_Sig(code(E.GENERAL))) == SigStatus.INCOMPLETE
    assert classify_signature(_Sig(0, 0, wrong=True)) == SigStatus.INVALID
