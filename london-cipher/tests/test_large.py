"""Large-file streaming: a 1 GiB round trip with bounded worker memory and
honest progress reporting."""

import hashlib
import os
import resource
import time

import pytest

from london_cipher.core.fileout import leftover_temp_files
from london_cipher.core.isolation import Callbacks

pytestmark = pytest.mark.slow
SIZE = 1024 * 1024 * 1024  # 1 GiB


def test_one_gib_roundtrip_bounded_memory(connected, workdir):
    alice, bob, _ = connected
    src = workdir / "big.bin"
    h = hashlib.sha256()
    block = os.urandom(4 * 1024 * 1024)
    with open(src, "wb") as f:
        for i in range(SIZE // len(block)):
            chunk = block[:-8] + i.to_bytes(8, "big")
            h.update(chunk)
            f.write(chunk)
    progress = []
    t0 = time.monotonic()
    enc = alice.service.encrypt_file(src, workdir, [bob.fingerprint],
                                     callbacks=Callbacks(progress=lambda d, t, p: progress.append((d, t))))
    t_enc = time.monotonic() - t0
    src.unlink()
    out = workdir / "dec"
    out.mkdir()
    t0 = time.monotonic()
    dec = bob.service.decrypt_file(enc.output_path, out, callbacks=bob.cb())
    t_dec = time.monotonic() - t0
    h2 = hashlib.sha256()
    with open(dec.output_path, "rb") as f:
        for chunk in iter(lambda: f.read(8 * 1024 * 1024), b""):
            h2.update(chunk)
    assert h2.digest() == h.digest() and dec.integrity_ok and dec.bytes_written == SIZE
    # Progress was measured on bytes actually consumed, against the real total
    assert progress[-1] == (SIZE, SIZE) and all(t == SIZE for _, t in progress)
    assert all(b >= a for (a, _), (b, _) in zip(progress, progress[1:]))
    # Peak RSS of any finished child process (workers and gpg) stays bounded
    peak_mib = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024
    print(f"\n1 GiB: encrypt {t_enc:.1f}s ({SIZE / t_enc / 2**20:.0f} MiB/s), "
          f"decrypt {t_dec:.1f}s ({SIZE / t_dec / 2**20:.0f} MiB/s), peak child RSS {peak_mib:.0f} MiB")
    assert peak_mib < 256, f"worker memory not bounded: {peak_mib:.0f} MiB"
    assert leftover_temp_files(out) == [] and leftover_temp_files(workdir) == []
