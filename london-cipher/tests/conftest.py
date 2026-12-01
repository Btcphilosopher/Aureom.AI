"""Shared fixtures: disposable keyrings for Alice (sender), Bob (recipient)
and Charlie (unrelated recipient).  Every person has a separate keyring, as
separate people would.  Passphrases are random per test session and are
supplied through the loopback passphrase callback."""

from __future__ import annotations

import os
import secrets
import shutil
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from london_cipher.core.backend import LocalChannel, shutdown_keyring  # noqa: E402
from london_cipher.core.isolation import Callbacks  # noqa: E402
from london_cipher.core.models import KeyGenSpec  # noqa: E402
from london_cipher.core.service import CipherService  # noqa: E402
from london_cipher.core.store import Store  # noqa: E402


@dataclass
class Person:
    name: str
    home: Path
    service: CipherService
    passphrase: str
    fingerprint: str
    store: Store

    def cb(self, **kw) -> Callbacks:
        return Callbacks(passphrase=lambda req: self.passphrase, **kw)

    def channel(self) -> LocalChannel:
        return LocalChannel(passphrase=lambda req: self.passphrase)

    def public_key(self) -> bytes:
        return self.service.keys.export_public([self.fingerprint])


def short_tmpdir(prefix: str) -> Path:
    d = Path(tempfile.mkdtemp(prefix=prefix, dir="/tmp"))
    os.chmod(d, 0o700)
    return d


def make_person(name: str, email: str, profile: str = "gnupg-default", expires: int = 365 * 24 * 3600) -> Person:
    home = short_tmpdir(f"lc-{name.lower()}-")
    store = Store(home / "app.sqlite3")
    svc = CipherService(home / "gnupg", store=store, passphrase_mode="loopback", label=f"{name} (test)")
    pw = "dev-" + secrets.token_urlsafe(12)
    key = svc.keys.generate(KeyGenSpec(name=name, email=email, comment="DEVELOPMENT ONLY - test key", profile=profile,
                                       expires_seconds=expires),
                            channel=LocalChannel(passphrase=lambda r: pw))
    return Person(name, home, svc, pw, key.fingerprint, store)


def destroy(p: Person) -> None:
    p.store.close()
    shutdown_keyring(p.service.home)
    shutil.rmtree(p.home, ignore_errors=True)


@pytest.fixture(scope="session")
def alice():
    p = make_person("Alice", "alice@example.invalid")
    yield p
    destroy(p)


@pytest.fixture(scope="session")
def bob():
    p = make_person("Bob", "bob@example.invalid")
    yield p
    destroy(p)


@pytest.fixture(scope="session")
def charlie():
    p = make_person("Charlie", "charlie@example.invalid")
    yield p
    destroy(p)


def exchange(importer: Person, owner: Person) -> None:
    """``importer`` imports ``owner``'s public key through preview + import."""
    data = owner.public_key()
    preview = importer.service.preview_import(data)
    importer.service.import_keys(data, [k.fingerprint for k in preview.keys])


@pytest.fixture(scope="session")
def connected(alice, bob, charlie):
    """Alice and Bob have each other's public keys; Charlie has Alice's."""
    exchange(alice, bob)
    exchange(bob, alice)
    exchange(charlie, alice)
    return alice, bob, charlie


@pytest.fixture
def workdir():
    d = short_tmpdir("lc-work-")
    yield d
    shutil.rmtree(d, ignore_errors=True)
