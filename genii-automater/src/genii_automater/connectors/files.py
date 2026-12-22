"""Folders: the project workspace, and remote servers over SFTP."""

from __future__ import annotations

import asyncio
import posixpath
from contextlib import contextmanager
from pathlib import Path, PurePosixPath
from typing import Any

from pydantic import Field, SecretStr

from ..core.errors import NotConfigured, NotFound, PermissionDenied, TransientError, ValidationFailed
from ..security.isolation import safe_filename, sha256_file, unique_path
from ..security.permissions import Level, Scope
from .base import CallContext, Connector, Model, OperationSpec


class SftpConfig(Model):
    host: str
    port: int = 22
    username: str
    password: SecretStr = SecretStr("")
    private_key: SecretStr = SecretStr("")
    host_key: str = Field(description="The server's public key, as 'ssh-ed25519 AAAA...'. Unknown servers are refused")
    root: str = Field("/", description="Everything outside this folder is refused")


class RemotePath(Model):
    path: str = "."


class Upload(Model):
    file: str
    path: str = Field(description="Remote folder")


class SftpConnector(Connector):
    kind, title, category = "sftp", "SFTP server", "Files"
    auth = "Password or private key; the server's host key must be given"
    config = SftpConfig
    tested = "Tested against a local SFTP server."

    @classmethod
    def standard_operations(cls) -> list[OperationSpec]:
        return [
            OperationSpec("list", Level.READ, "List a remote folder", RemotePath, "files"),
            OperationSpec("download", Level.PREPARE, "Copy a remote file into this run's output folder", RemotePath, "file"),
            OperationSpec("upload", Level.COMMIT, "Copy a file to the server. An existing file is never replaced", Upload, "path", idempotent=False, scopes=(Scope.CONNECTOR_COMMIT, Scope.FILES_READ), key=("file", "path")),
        ]  # fmt: skip

    @contextmanager
    def _open(self) -> Any:
        try:
            import paramiko
        except ImportError as exc:
            raise NotConfigured("SFTP needs the 'sftp' extra (paramiko)") from exc
        import base64
        import io

        c: SftpConfig = self.cfg
        kind, _, blob = c.host_key.strip().partition(" ")
        client = paramiko.SSHClient()
        client.set_missing_host_key_policy(paramiko.RejectPolicy())
        name = c.host if c.port == 22 else f"[{c.host}]:{c.port}"
        client.get_host_keys().add(name, kind, paramiko.PKey.from_type_string(kind, base64.b64decode(blob.split()[0])))
        key = None
        if c.private_key.get_secret_value():
            for cls in (paramiko.Ed25519Key, paramiko.ECDSAKey, paramiko.RSAKey):
                try:
                    key = cls.from_private_key(io.StringIO(c.private_key.get_secret_value()))
                    break
                except paramiko.SSHException:
                    continue
        try:
            client.connect(c.host, c.port, c.username, c.password.get_secret_value() or None, pkey=key, timeout=15, allow_agent=False, look_for_keys=False)  # fmt: skip
        except paramiko.BadHostKeyException as exc:
            raise PermissionDenied(f"{c.host} presented a different host key than the one configured") from exc
        except paramiko.AuthenticationException as exc:
            raise PermissionDenied(f"{c.host} refused the credentials") from exc
        except (OSError, paramiko.SSHException) as exc:
            raise TransientError(f"could not reach {c.host}: {exc}") from exc
        try:
            yield client.open_sftp()
        finally:
            client.close()

    def _path(self, value: str) -> str:
        root = posixpath.normpath(self.cfg.root)
        full = posixpath.normpath(posixpath.join(root, value.lstrip("/")))
        if not PurePosixPath(full).is_relative_to(root):
            raise PermissionDenied(f"'{value}' is outside the configured folder")
        return full

    async def check(self) -> str:
        n = len((await self.call("list", {}, None))["files"])  # type: ignore[arg-type]
        return f"signed in; {n} items in the configured folder"

    async def call(self, operation: str, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        self.operation(operation)
        await self.limit.wait()
        return await asyncio.to_thread(getattr(self, f"_{operation}"), params, ctx)

    def _list(self, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        with self._open() as sftp:
            import stat

            items = sftp.listdir_attr(self._path(RemotePath.model_validate(params).path))
            return {
                "files": [{"name": a.filename, "size": a.st_size, "folder": stat.S_ISDIR(a.st_mode)} for a in items]
            }

    def _download(self, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        remote = self._path(RemotePath.model_validate(params).path)
        target = unique_path(Path(ctx.outdir) / safe_filename(posixpath.basename(remote)))
        with self._open() as sftp:
            try:
                sftp.get(remote, str(target))
            except FileNotFoundError as exc:
                raise NotFound(f"'{remote}' does not exist on the server") from exc
        return {"file": ctx.workspace.relative(target), "sha256": sha256_file(target)}

    def _upload(self, params: dict[str, Any], ctx: CallContext) -> dict[str, Any]:
        p = Upload.model_validate(params)
        source = ctx.workspace.resolve(p.file)
        remote = self._path(posixpath.join(p.path, source.name))
        with self._open() as sftp:
            try:
                sftp.stat(remote)
                raise ValidationFailed(f"'{remote}' already exists on the server and is not replaced")
            except FileNotFoundError:
                pass
            partial = f"{remote}.part"
            sftp.put(str(source), partial)
            sftp.rename(partial, remote)  # the final name appears only once the file is complete
        return {"path": remote, "size": source.stat().st_size}
