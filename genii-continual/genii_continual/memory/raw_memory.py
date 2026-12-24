"""Raw memory: the immutable, exactly recoverable archive of original source bytes.

Files are split into content-defined chunks (Rust backend when built), each chunk is compressed losslessly and stored
once under its SHA-256. A manifest lists the chunks of each file. Successive versions of a dataset therefore share
most of their storage, and every restore is verified against the original hash.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..common import native
from ..common.hashing import sha256_bytes
from ..compression.lossless_compression import compress_bytes, decompress_bytes
from ..infrastructure.object_store import ObjectStore


@dataclass
class ArchiveResult:
    manifest_key: str
    sha256: str
    size: int
    chunks: int
    new_chunks: int
    stored_bytes_added: int


class RawArchive:
    def __init__(self, store: ObjectStore, codec: str = "zstd", level: int = 19, chunking: bool = True,
                 min_size: int = 2048, avg_size: int = 8192, max_size: int = 65536) -> None:
        self.store = store
        self.codec = codec
        self.level = level
        self.chunking = chunking
        self.sizes = (min_size, avg_size, max_size)

    def manifest_key(self, sha256: str) -> str:
        return f"archive/manifests/{sha256[:2]}/{sha256}.json"

    def store_bytes(self, data: bytes, metadata: dict[str, Any] | None = None) -> ArchiveResult:
        digest = sha256_bytes(data)
        key = self.manifest_key(digest)
        if self.store.exists(key):
            manifest = json.loads(self.store.get(key))
            return ArchiveResult(key, digest, len(data), len(manifest["chunks"]), 0, 0)
        if self.chunking and len(data) > self.sizes[0]:
            pieces = native.cdc_chunks(data, *self.sizes)
        else:
            pieces = [native.Chunk(0, len(data), digest)]
        entries = []
        missing: dict[str, native.Chunk] = {}
        for piece in pieces:
            chunk_key = f"archive/chunks/{piece.sha256[:2]}/{piece.sha256}.{self.codec}"
            if chunk_key not in missing and not self.store.exists(chunk_key):
                missing[chunk_key] = piece
            entries.append({"sha256": piece.sha256, "length": piece.length, "key": chunk_key})
        blocks = [data[p.offset:p.offset + p.length] for p in missing.values()]
        if self.codec == "zstd":
            payloads = native.zstd_compress_many(blocks, self.level)  # parallel in Rust; standard zstd frames
        else:
            payloads = [compress_bytes(b, self.codec, self.level) for b in blocks]
        for chunk_key, payload in zip(missing, payloads, strict=True):
            self.store.put(chunk_key, payload)
        new_chunks = len(missing)
        added = sum(len(x) for x in payloads)
        manifest = {"sha256": digest, "size": len(data), "codec": self.codec, "chunks": entries,
                    "chunker": native.BACKEND, "metadata": metadata or {}}
        encoded = json.dumps(manifest, sort_keys=True).encode()
        self.store.put(key, encoded)
        return ArchiveResult(key, digest, len(data), len(entries), new_chunks, added + len(encoded))

    def store_file(self, path: str | Path, metadata: dict[str, Any] | None = None) -> ArchiveResult:
        return self.store_bytes(Path(path).read_bytes(), metadata)

    def restore(self, manifest_key: str) -> bytes:
        manifest = json.loads(self.store.get(manifest_key))
        parts = []
        for entry in manifest["chunks"]:
            chunk = decompress_bytes(self.store.get(entry["key"]), manifest["codec"])
            if sha256_bytes(chunk) != entry["sha256"]:
                raise RuntimeError(f"archive chunk {entry['key']} is corrupt")
            parts.append(chunk)
        data = b"".join(parts)
        if sha256_bytes(data) != manifest["sha256"]:
            raise RuntimeError(f"restored bytes for {manifest_key} do not match the original hash")
        return data

    def stats(self) -> dict[str, int]:
        logical = 0
        manifests = 0
        for key in self.store.list("archive/manifests"):
            manifests += 1
            logical += int(json.loads(self.store.get(key))["size"])
        stored = sum(self.store.size(k) for k in self.store.list("archive"))
        return {"files": manifests, "logical_bytes": logical, "stored_bytes": stored}
