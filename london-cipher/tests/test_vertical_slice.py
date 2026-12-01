"""Vertical slice: import a public key -> encrypt a file -> decrypt it through
the backend -> confirm integrity -> safely write the recovered output."""

import os
import stat

from london_cipher.core.fileout import leftover_temp_files
from london_cipher.core.models import IdentityState


def test_vertical_slice(alice, bob, workdir):
    # 1. Alice previews and imports Bob's public key (it is NOT marked verified)
    data = bob.public_key()
    preview = alice.service.preview_import(data)
    assert [k.fingerprint for k in preview.keys] == [bob.fingerprint]
    assert not preview.contains_secret
    assert any("does not verify who controls it" in w for w in preview.warnings)
    outcome = alice.service.import_keys(data, [bob.fingerprint])
    assert bob.fingerprint in outcome.fingerprints
    bob_in_alice = alice.service.keys.get(bob.fingerprint)
    assert alice.service.identity_state(bob_in_alice) == IdentityState.UNVERIFIED
    assert bob_in_alice.owner_trust in ("unknown", "undefined")  # GnuPG trust untouched

    # 2. Alice encrypts a file to Bob
    src = workdir / "quarterly report.txt"
    content = os.urandom(300_000) + "\n£ sterling ✓\n".encode()
    src.write_bytes(content)
    out_dir = workdir / "out"
    out_dir.mkdir()
    enc = alice.service.encrypt_file(src, out_dir, [bob.fingerprint])
    assert enc.recipients[0].fingerprint == bob.fingerprint
    assert enc.recipients[0].encryption_subkey and enc.recipients[0].encryption_subkey != bob.fingerprint
    assert not enc.includes_sender  # Alice did not add herself
    ciphertext = open(enc.output_path, "rb").read()
    assert content not in ciphertext and src.read_bytes() == content  # source untouched

    # 3. Bob decrypts through the backend; 4. integrity confirmed; 5. safe output
    dec_dir = workdir / "dec"
    dec_dir.mkdir()
    ct_copy = dec_dir / os.path.basename(enc.output_path)
    ct_copy.write_bytes(ciphertext)
    rep = bob.service.decrypt_file(ct_copy, dec_dir, callbacks=bob.cb())
    assert rep.decryption_ok and rep.integrity_ok
    assert rep.output_written and rep.output_path.endswith("quarterly report.txt")
    assert open(rep.output_path, "rb").read() == content
    assert stat.S_IMODE(os.stat(rep.output_path).st_mode) == 0o600  # plaintext is private
    assert rep.decrypted_with == bob.fingerprint
    assert not rep.signature_present
    assert leftover_temp_files(dec_dir) == []
