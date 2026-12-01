"""Working demonstration with disposable development identities.

Alice (sender), Bob (recipient) and Charlie (unrelated recipient) each get
their own *disposable* keyring, exactly as three different people would.
Every identity is labelled "DEVELOPMENT ONLY", uses the reserved
``example.invalid`` domain, and is protected by a passphrase generated
randomly for this run.  Nothing is uploaded; all keyrings are destroyed at
the end (unless ``keep=True`` for inspection).

Run:  python -m london_cipher demo [--out DIR] [--keep]
"""

from __future__ import annotations

import json
import os
import secrets
import shutil
import tempfile
import threading
import time
import traceback
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Callable

from .core.backend import LocalChannel, shutdown_keyring
from .core.errors import LCError, NoSecretKey, OperationCancelled, PolicyViolation
from .core.fileout import leftover_temp_files
from .core.isolation import Callbacks
from .core.models import IdentityState, KeyGenSpec, SigStatus, fmt_fingerprint
from .core.service import CipherService
from .core.store import Store

DEV_COMMENT = "DEVELOPMENT ONLY - London Cipher demonstration"


@dataclass
class DemoPerson:
    name: str
    role: str
    root: Path
    service: CipherService
    store: Store
    passphrase: str
    fingerprint: str = ""

    def cb(self, **kw) -> Callbacks:
        return Callbacks(passphrase=lambda req: self.passphrase, **kw)

    def channel(self) -> LocalChannel:
        return LocalChannel(passphrase=lambda req: self.passphrase)


@dataclass
class StepResult:
    number: int
    title: str
    passed: bool
    details: list[str] = field(default_factory=list)
    seconds: float = 0.0


def _person(base: Path, name: str, role: str) -> DemoPerson:
    root = base / name.lower()
    root.mkdir(mode=0o700)
    store = Store(root / "london-cipher.sqlite3")
    svc = CipherService(root / "gnupg", store=store, passphrase_mode="loopback",
                        label=f"{name} demo keyring (disposable)")
    return DemoPerson(name, role, root, svc, store, passphrase="demo-" + secrets.token_urlsafe(15))


def _gen(p: DemoPerson, profile: str = "gnupg-default") -> None:
    key = p.service.keys.generate(
        KeyGenSpec(name=p.name, email=f"{p.name.lower()}@example.invalid", comment=DEV_COMMENT, profile=profile,
                   expires_seconds=90 * 24 * 3600),
        channel=p.channel())
    p.fingerprint = key.fingerprint


class Demo:
    def __init__(self, out_dir: Path | None = None, log: Callable[[str], None] = print, keep: bool = False,
                 large_file_mib: int = 256):
        self.log = log
        self.keep = keep
        self.large_mib = large_file_mib
        self.base = Path(tempfile.mkdtemp(prefix="lc-demo-", dir="/tmp" if os.path.isdir("/tmp") else None))
        os.chmod(self.base, 0o700)
        self.files = self.base / "files"
        self.files.mkdir()
        self.out_dir = Path(out_dir) if out_dir else None
        self.results: list[StepResult] = []
        self.people: dict[str, DemoPerson] = {}

    # ------------------------------------------------------------------
    def step(self, number: int, title: str, fn) -> StepResult:
        self.log(f"\n[{number:>2}] {title}")
        t = time.monotonic()
        res = StepResult(number, title, False)
        try:
            details = fn() or []
            res.passed = True
            res.details = details
        except Exception as e:  # report and continue with the remaining steps
            res.details = [f"ERROR: {type(e).__name__}: {e}"]
            if not isinstance(e, LCError):
                res.details.append(traceback.format_exc(limit=3))
        res.seconds = round(time.monotonic() - t, 2)
        for d in res.details:
            self.log(f"     {d}")
        self.log(f"     => {'PASS' if res.passed else 'FAIL'} ({res.seconds}s)")
        self.results.append(res)
        return res

    # ------------------------------------------------------------------
    def run(self) -> list[StepResult]:
        self.log("London Cipher - demonstration with disposable DEVELOPMENT ONLY identities")
        self.log(f"Working directory: {self.base} (removed at the end{' unless --keep' if not self.keep else ', kept'})")
        try:
            a = self.people["alice"] = _person(self.base, "Alice", "sender")
            b = self.people["bob"] = _person(self.base, "Bob", "recipient")
            c = self.people["charlie"] = _person(self.base, "Charlie", "unrelated recipient")
            state: dict = {}

            def s1():
                out = []
                for p in (a, b, c):
                    _gen(p)
                    k = p.service.keys.get(p.fingerprint)
                    out.append(f"{p.name} ({p.role}): {fmt_fingerprint(k.fingerprint)}")
                    for sk in k.subkeys:
                        out.append(f"    {sk.role:<32} {sk.algorithm:<8} {sk.fingerprint}")
                out.append("Each identity lives in its own disposable keyring; passphrases are random for this run.")
                return out
            self.step(1, "Generate keys for Alice, Bob and Charlie", s1)

            def s2():
                exported = b.service.export_public_to([b.fingerprint], self.files)
                data = exported.read_bytes()
                preview = a.service.preview_import(data)
                k = preview.keys[0]
                out = [f"Bob exported {exported.name} ({len(data)} bytes, armoured public key).",
                       f"Alice's import preview: fingerprint {k.fingerprint}",
                       f"    claimed identity: {k.primary_uid.uid}", f"    secret key present: {preview.contains_secret}",
                       f"    revoked: {k.revoked}, expires: {time.strftime('%Y-%m-%d', time.gmtime(k.expires))}"]
                out += [f"    warning: {w}" for w in preview.warnings]
                outcome = a.service.import_keys(data, [k.fingerprint])
                imported = a.service.keys.get(b.fingerprint)
                state_label = a.service.identity_state(imported)
                assert state_label == IdentityState.UNVERIFIED
                out.append(f"Imported {outcome.imported} key; Alice's identity label for it: {state_label.value} "
                           "(import never verifies identity).")
                # Bob and Charlie also need Alice's public key for later steps
                for other in (b, c):
                    d = a.service.keys.export_public([a.fingerprint])
                    other.service.import_keys(d, [a.fingerprint])
                out.append("Bob and Charlie imported Alice's public key the same way.")
                return out
            self.step(2, "Export Bob's public key and import it into Alice's keyring", s2)

            def s3():
                told_by_bob = fmt_fingerprint(b.fingerprint)  # read out by Bob over an independent channel
                seen_by_alice = fmt_fingerprint(a.service.keys.get(b.fingerprint).fingerprint)
                match = "".join(told_by_bob.split()) == "".join(seen_by_alice.split())
                assert match
                cid = a.store.add_contact("Bob (demo)")
                a.store.link_key(cid, b.fingerprint)
                a.store.set_key_state(cid, b.fingerprint, IdentityState.FINGERPRINT_CHECKED,
                                      "compared full fingerprint read aloud by Bob (simulated independent channel)")
                st = a.service.identity_state(a.service.keys.get(b.fingerprint))
                return [f"Bob reads out:     {told_by_bob}", f"Alice's keyring:   {seen_by_alice}",
                        f"Full fingerprints match: {match}. Alice marks Bob's key '{st.value}'.",
                        "GnuPG owner trust is unchanged (application label only)."]
            self.step(3, "Check the recipient fingerprint", s3)

            def s4():
                text = "Bob, the meeting moves to Thursday 10:00 at the Barbican. - Alice"
                review = a.service.review_recipients([b.fingerprint])[0]
                rep = a.service.encrypt_message(text, [b.fingerprint, a.fingerprint], signer=a.fingerprint, callbacks=a.cb())
                state["message"] = rep.ciphertext
                state["text"] = text
                out = ["Pre-execution review:"]
                for r in rep.recipients:
                    out.append(f"    recipient {r.fingerprint} ({r.identity}) via encryption subkey {r.encryption_subkey}")
                out += [f"    identity: {review.identity.value}; warnings: {review.assessment.warnings or 'none'}",
                        f"Signed by {rep.signed_by}; sender included as recipient: {rep.includes_sender}",
                        f"Ciphertext: {len(rep.ciphertext)} bytes, begins {rep.ciphertext[:27].decode()}",
                        "Note: the encrypted body does not hide recipient key IDs, message size or traffic metadata."]
                return out
            self.step(4, "Encrypt (and sign) a message to Bob", s4)

            def s5():
                d = b.service.decrypt_message(state["message"], callbacks=b.cb())
                assert d.plaintext.decode() == state["text"]
                s = d.verification.signatures[0]
                return [f"Decryption succeeded: {d.decryption_ok}", f"Integrity: {d.integrity_ok} ({d.integrity_detail}; {d.cipher})",
                        f"Decrypted with Bob's key {d.decrypted_with}",
                        f"Signature present: {d.signature_present}; status: {s.status.value}; signer {s.primary_fingerprint}",
                        f"Signer identity (Bob's view): {s.identity_state.value} - Bob has not checked Alice's fingerprint yet",
                        f"Plaintext: {d.plaintext.decode()!r}"]
            self.step(5, "Decrypt with Bob's private key", s5)

            def s6():
                try:
                    c.service.decrypt_message(state["message"], callbacks=c.cb())
                except NoSecretKey as e:
                    return [f"Charlie's attempt failed as expected: {e.message}", "No plaintext was produced."]
                raise AssertionError("Charlie should not be able to decrypt")
            self.step(6, "Confirm Charlie cannot decrypt", s6)

            def s7():
                doc = self.files / "Contract – Thames Wharf.pdf"
                doc.write_bytes(b"%PDF-1.7\n% demo document\n" + os.urandom(200_000))
                rep = a.service.sign_file(doc, self.files, a.fingerprint, armor=True, callbacks=a.cb())
                state["doc"], state["sig"] = doc, Path(rep.output_path)
                return [f"Signed {doc.name} ({rep.input_bytes} bytes)", f"Detached signature: {Path(rep.output_path).name}",
                        f"Signer {rep.signer_fingerprint}, hash {rep.hash_algo}, time {time.strftime('%Y-%m-%d %H:%M:%S UTC', time.gmtime(rep.created))}"]
            self.step(7, "Alice signs a file (detached signature)", s7)

            def s8():
                v = b.service.verify_detached(state["doc"], state["sig"])
                s = v.signatures[0]
                assert s.status == SigStatus.VALID
                out = [f"Cryptographic result: {s.status.value} (signing subkey {s.fingerprint})",
                       f"Signer primary key: {s.primary_fingerprint}",
                       f"Claimed identity: {s.claimed_identity}",
                       f"Signer identity verified: {s.identity_state.value}  <- separate from signature validity",
                       f"GnuPG web-of-trust validity: {s.gnupg_validity}"]
                cid = b.store.add_contact("Alice (demo)")
                b.store.link_key(cid, a.fingerprint)
                b.store.set_key_state(cid, a.fingerprint, IdentityState.FINGERPRINT_CHECKED, "simulated in-person check")
                v2 = b.service.verify_detached(state["doc"], state["sig"])
                out.append(f"After Bob checks Alice's fingerprint: identity {v2.signatures[0].identity_state.value}, "
                           f"signature still {v2.signatures[0].status.value}")
                return out
            self.step(8, "Bob verifies the signature", s8)

            def s9():
                data = bytearray(state["doc"].read_bytes())
                data[5000] ^= 0x01
                tampered = self.files / "Contract – Thames Wharf (modified).pdf"
                tampered.write_bytes(bytes(data))
                v = b.service.verify_detached(tampered, state["sig"])
                assert v.signatures[0].status == SigStatus.INVALID
                return ["Flipped one bit at offset 5000.", f"Verification result: {v.signatures[0].status.value} "
                        "- the modification is detected."]
            self.step(9, "Modify the file and detect verification failure", s9)

            def s10():
                out = []
                # (a) a sign-only key: no encryption subkey
                ctx = c.service.keys._backend(c.channel()).context()
                res = ctx.create_key(f"Charlie Signing-Only ({DEV_COMMENT}) <charlie-sign@example.invalid>",
                                     algorithm="ed25519", expires_in=86400, sign=True, certify=True, passphrase=True)
                data = c.service.keys.export_public([res.fpr])
                a.service.import_keys(data, [res.fpr])
                # (b) a revoked key
                rev = _person(self.base, "Revoked", "revoked identity")
                _gen(rev)
                a.service.import_keys(rev.service.keys.export_public([rev.fingerprint]), [rev.fingerprint])
                cert = rev.service.keys.revocation_certificate_path(rev.fingerprint).read_bytes()
                a.service.apply_revocation(rev.fingerprint, cert, guard_strip_confirmed=True)
                rev.store.close()
                shutdown_keyring(rev.service.home)
                for fpr, label in ((res.fpr, "sign-only key"), (rev.fingerprint, "revoked key")):
                    review = a.service.review_recipients([fpr])[0]
                    try:
                        a.service.encrypt_message("should not be sent", [fpr])
                        raise AssertionError(f"{label} was accepted")
                    except PolicyViolation:
                        out.append(f"{label} {fpr}: REJECTED - {' '.join(review.assessment.reasons)}")
                return out
            self.step(10, "Reject unsuitable recipient keys", s10)

            def s11():
                big = self.files / "large-dataset.bin"
                with open(big, "wb") as f:
                    chunk = os.urandom(1024 * 1024)
                    for _ in range(self.large_mib):
                        f.write(chunk)
                cancel = threading.Event()
                seen = {"max": 0}

                def progress(done, total, phase):
                    seen["max"] = max(seen["max"], done)
                    if total and done >= total * 0.10:
                        cancel.set()
                outdir = self.files / "cancel-out"
                outdir.mkdir()
                t = time.monotonic()
                try:
                    a.service.encrypt_file(big, outdir, [b.fingerprint], callbacks=Callbacks(progress=progress, cancel_event=cancel))
                    raise AssertionError("operation was not cancelled")
                except OperationCancelled as exc:
                    took = time.monotonic() - t
                    message = exc.message
                left = list(outdir.iterdir())
                assert not left and not leftover_temp_files(outdir)
                big.unlink()
                return [f"Encrypting a {self.large_mib} MiB file; cancelled after {seen['max'] / 2**20:.1f} MiB "
                        f"({100 * seen['max'] / (self.large_mib * 2**20):.0f}% reported progress).",
                        f"Stopped in {took:.2f}s: {message}", "Output folder is empty: no partial or temporary files remain."]
            self.step(11, "Cancel a large-file operation", s11)

            def s12():
                res = a.service.create_backup(a.fingerprint, self.files, confirmed=True, channel=a.channel(), callbacks=a.cb())
                out = [f"Backup folder: {Path(res['folder']).name}"]
                out += [f"    {i['file']}  [{i['sensitivity']}]" for i in res["items"]]
                secret = next(Path(res["folder"]) / i["file"] for i in res["items"] if i["file"].endswith("-SECRET.asc"))
                report = a.service.verify_backup(secret, expected_fingerprint=a.fingerprint, callbacks=a.cb())
                out += [f"    {'ok ' if ch.ok else 'FAIL'} {ch.name}: {ch.detail}" for ch in report.checks]
                assert report.ok
                out.append("The temporary test keyring was destroyed after the check.")
                return out
            self.step(12, "Back up Alice's key and restore it into a temporary test keyring", s12)
        finally:
            self._finish()
        return self.results

    def _finish(self):
        passed = sum(r.passed for r in self.results)
        self.log(f"\nSummary: {passed}/{len(self.results)} steps passed.")
        if self.out_dir:
            self.out_dir.mkdir(parents=True, exist_ok=True)
            (self.out_dir / "demo-results.json").write_text(json.dumps([asdict(r) for r in self.results], indent=2))
        for p in self.people.values():
            try:
                p.store.close()
            except Exception:
                pass
            if not self.keep:
                shutdown_keyring(p.service.home)
        if not self.keep:
            shutil.rmtree(self.base, ignore_errors=True)


def run_demo(out_dir: str | None = None, keep: bool = False, large_file_mib: int = 256,
             log: Callable[[str], None] = print) -> bool:
    demo = Demo(Path(out_dir) if out_dir else None, log=log, keep=keep, large_file_mib=large_file_mib)
    results = demo.run()
    return all(r.passed for r in results) and len(results) == 12


def prepare_demo_workspace(base: Path) -> dict:
    """Disposable keyring set for exploring the GUI: Alice's keyring with Bob's
    and Charlie's public keys imported.  Returns paths and the random
    development passphrases (displayed to the user in the demo banner)."""
    base = Path(base)
    people = {}
    for name, role in (("Alice", "sender"), ("Bob", "recipient"), ("Charlie", "unrelated recipient")):
        p = _person(base, name, role)
        _gen(p)
        people[name.lower()] = p
    a = people["alice"]
    for other in ("bob", "charlie"):
        o = people[other]
        a.service.import_keys(o.service.keys.export_public([o.fingerprint]), [o.fingerprint])
    info = {"alice_home": str(a.service.home), "alice_store": str(a.store.path),
            "passphrases": {k: v.passphrase for k, v in people.items()},
            "fingerprints": {k: v.fingerprint for k, v in people.items()},
            "homes": {k: str(v.service.home) for k, v in people.items()}}
    for p in people.values():
        p.store.close()
    return info
