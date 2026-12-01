"""(Re)create the demonstration fixtures in ./fixtures.

Fixtures deliberately contain NO keys and NO passphrases. Development
identities (Alice, Bob, Charlie) are generated at run time in disposable
keyrings by `london-cipher demo` or `london-cipher --demo-keyring`."""

import io
import tarfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / "fixtures"


def write(rel: str, data: bytes | str) -> None:
    p = ROOT / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)


def evil_tar(rel: str, members: list[tuple[str, str]]) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w", format=tarfile.PAX_FORMAT) as t:
        for name, kind in members:
            ti = tarfile.TarInfo(name)
            ti.mtime = 1_700_000_000
            if kind == "symlink":
                ti.type, ti.linkname = tarfile.SYMTYPE, "/etc/passwd"
                t.addfile(ti)
            else:
                data = b"fixture\n"
                ti.size = len(data)
                t.addfile(ti, io.BytesIO(data))
    write(rel, buf.getvalue())


def main() -> None:
    write("documents/sample-message.txt",
          "Bob — the meeting moves to Thursday 10:00 at the Barbican.\n£5 for coffee ☕. — Alice\n")
    write("documents/Contract – Thames Wharf.txt",
          "THAMES WHARF SERVICES AGREEMENT (fictional demonstration document)\n\n" + "Clause text.\n" * 200)
    write("documents/résumé 日本語 ✓.txt", "Unicode file name fixture\n")
    folder = "documents/Project folder"
    write(f"{folder}/notes.md", "# Notes\n\nA folder to try the explicit archive workflow.\n")
    write(f"{folder}/data/figures.csv", "quarter,value\nQ1,10\nQ2,12\n")
    write("malformed/not-a-key.asc", "This is not an OpenPGP key.\n")
    write("malformed/garbage-armour.asc",
          "-----BEGIN PGP PUBLIC KEY BLOCK-----\n\nAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA\n=AAAA\n-----END PGP PUBLIC KEY BLOCK-----\n")
    write("malformed/message-not-a-key.asc", "-----BEGIN PGP MESSAGE-----\n\nhQ==\n-----END PGP MESSAGE-----\n")
    write("malformed/not-encrypted.gpg", b"plain bytes pretending to be OpenPGP\n" * 4)
    evil_tar("archives/path-traversal.tar", [("../../escaped.txt", "file")])
    evil_tar("archives/absolute-path.tar", [("/tmp/absolute.txt", "file")])
    evil_tar("archives/symlink.tar", [("link-to-passwd", "symlink")])
    evil_tar("archives/benign.tar", [("benign/readme.txt", "file"), ("benign/sub/data.txt", "file")])
    print(f"fixtures written to {ROOT}")


if __name__ == "__main__":
    main()
