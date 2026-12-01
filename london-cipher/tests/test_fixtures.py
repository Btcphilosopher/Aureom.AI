"""The shipped fixtures behave as documented in fixtures/README.md."""

from pathlib import Path

import pytest

from london_cipher.core import archive
from london_cipher.core.errors import DecryptionFailed, InputRejected

FIX = Path(__file__).resolve().parents[1] / "fixtures"


def test_no_key_material_is_shipped():
    for p in FIX.rglob("*"):
        if p.is_file():
            data = p.read_bytes()
            assert b"PRIVATE KEY BLOCK" not in data and b"PUBLIC KEY BLOCK-----\n\nm" not in data


@pytest.mark.parametrize("name", ["not-a-key.asc", "garbage-armour.asc", "message-not-a-key.asc"])
def test_malformed_key_fixtures_rejected(bob, name):
    with pytest.raises(InputRejected):
        bob.service.preview_import((FIX / "malformed" / name).read_bytes())


def test_not_encrypted_fixture_rejected(bob, workdir):
    with pytest.raises((InputRejected, DecryptionFailed)):
        bob.service.decrypt_file(FIX / "malformed" / "not-encrypted.gpg", workdir, callbacks=bob.cb())
    assert list(workdir.iterdir()) == []


@pytest.mark.parametrize("name,safe", [("benign.tar", True), ("path-traversal.tar", False),
                                       ("absolute-path.tar", False), ("symlink.tar", False)])
def test_archive_fixtures(name, safe):
    assert archive.inspect_archive(FIX / "archives" / name).safe is safe
