"""Object storage: a local directory by default, S3-compatible storage when configured.

Keys under ``archive/`` are immutable: once written they can never be overwritten with different bytes or deleted
through this interface, and local files are made read-only. That is how the original-data archive stays intact.
"""

from __future__ import annotations

import io
import os
import stat
import tempfile
from abc import ABC, abstractmethod
from collections.abc import Iterator
from pathlib import Path

from ..common.hashing import sha256_bytes

IMMUTABLE_PREFIXES = ("archive/",)


class ImmutableObjectError(RuntimeError):
    pass


class ObjectStore(ABC):
    @abstractmethod
    def put(self, key: str, data: bytes, immutable: bool | None = None) -> str: ...

    @abstractmethod
    def get(self, key: str) -> bytes: ...

    @abstractmethod
    def exists(self, key: str) -> bool: ...

    @abstractmethod
    def delete(self, key: str) -> None: ...

    @abstractmethod
    def list(self, prefix: str = "") -> Iterator[str]: ...

    @abstractmethod
    def size(self, key: str) -> int: ...

    def put_text(self, key: str, text: str) -> str:
        return self.put(key, text.encode("utf-8"))

    def get_text(self, key: str) -> str:
        return self.get(key).decode("utf-8")

    def put_content_addressed(self, prefix: str, data: bytes, suffix: str = "") -> str:
        digest = sha256_bytes(data)
        key = f"{prefix.rstrip('/')}/{digest[:2]}/{digest}{suffix}"
        if not self.exists(key):
            self.put(key, data)
        return key

    def local_path(self, key: str) -> Path | None:
        return None

    @staticmethod
    def is_immutable(key: str) -> bool:
        return key.startswith(IMMUTABLE_PREFIXES)


class LocalObjectStore(ObjectStore):
    def __init__(self, root: str | Path) -> None:
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        clean = key.lstrip("/")
        path = (self.root / clean).resolve()
        if self.root.resolve() not in path.parents and path != self.root.resolve():
            raise ValueError(f"object key escapes the store: {key!r}")
        return path

    def put(self, key: str, data: bytes, immutable: bool | None = None) -> str:
        immutable = self.is_immutable(key) if immutable is None else immutable
        path = self._path(key)
        if path.exists():
            if immutable:
                if sha256_bytes(path.read_bytes()) != sha256_bytes(data):
                    raise ImmutableObjectError(f"refusing to overwrite immutable object {key}")
                return key
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(data)
            if path.exists():
                os.chmod(path, stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
            os.replace(tmp, path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise
        if immutable:
            os.chmod(path, stat.S_IRUSR | stat.S_IRGRP | stat.S_IROTH)
        return key

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).exists()

    def delete(self, key: str) -> None:
        if self.is_immutable(key):
            raise ImmutableObjectError(f"refusing to delete immutable object {key}")
        path = self._path(key)
        if path.exists():
            path.unlink()

    def list(self, prefix: str = "") -> Iterator[str]:
        base = self._path(prefix) if prefix else self.root
        if base.is_file():
            yield prefix
            return
        if not base.exists():
            return
        for path in sorted(base.rglob("*")):
            if path.is_file() and not path.name.startswith(".tmp-"):
                yield str(path.relative_to(self.root))

    def size(self, key: str) -> int:
        return self._path(key).stat().st_size

    def local_path(self, key: str) -> Path | None:
        return self._path(key)


class S3ObjectStore(ObjectStore):  # pragma: no cover - needs an S3 endpoint
    """S3, MinIO or R2. Immutability is enforced here and should also be enforced with bucket object lock."""

    def __init__(self, bucket: str, prefix: str = "", endpoint_url: str | None = None) -> None:
        import boto3  # optional dependency

        self.bucket = bucket
        self.prefix = prefix.strip("/")
        self.client = boto3.client("s3", endpoint_url=endpoint_url)

    def _key(self, key: str) -> str:
        return f"{self.prefix}/{key.lstrip('/')}" if self.prefix else key.lstrip("/")

    def put(self, key: str, data: bytes, immutable: bool | None = None) -> str:
        immutable = self.is_immutable(key) if immutable is None else immutable
        if immutable and self.exists(key):
            if sha256_bytes(self.get(key)) != sha256_bytes(data):
                raise ImmutableObjectError(f"refusing to overwrite immutable object {key}")
            return key
        self.client.upload_fileobj(io.BytesIO(data), self.bucket, self._key(key))
        return key

    def get(self, key: str) -> bytes:
        buffer = io.BytesIO()
        self.client.download_fileobj(self.bucket, self._key(key), buffer)
        return buffer.getvalue()

    def exists(self, key: str) -> bool:
        try:
            self.client.head_object(Bucket=self.bucket, Key=self._key(key))
            return True
        except Exception:
            return False

    def delete(self, key: str) -> None:
        if self.is_immutable(key):
            raise ImmutableObjectError(f"refusing to delete immutable object {key}")
        self.client.delete_object(Bucket=self.bucket, Key=self._key(key))

    def list(self, prefix: str = "") -> Iterator[str]:
        paginator = self.client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=self._key(prefix)):
            for item in page.get("Contents", []):
                key = item["Key"]
                yield key[len(self.prefix) + 1:] if self.prefix else key

    def size(self, key: str) -> int:
        return int(self.client.head_object(Bucket=self.bucket, Key=self._key(key))["ContentLength"])


def make_object_store(settings) -> ObjectStore:  # noqa: ANN001 - Settings, imported lazily to avoid a cycle
    cfg = settings.storage.object_store
    if cfg.kind == "s3":
        if not cfg.bucket:
            raise ValueError("storage.object_store.bucket is required for s3")
        return S3ObjectStore(cfg.bucket, cfg.prefix, cfg.endpoint_url)
    return LocalObjectStore(settings.path("objects"))
