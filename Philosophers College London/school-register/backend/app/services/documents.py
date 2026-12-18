"""Secure document storage.

Files are encrypted with AES-256-GCM (bound to their storage key as associated data)
before being written to the storage backend. The default backend is the local
filesystem directory configured by DOCUMENT_STORAGE_PATH; production deployments can
mount an encrypted volume or replace `_Backend` with an S3-compatible implementation.
"""
from __future__ import annotations

import mimetypes
import secrets
import uuid
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy.orm import Session

from app import models as m
from app.core.config import get_settings
from app.core.crypto import decrypt_bytes, encrypt_bytes, sha256_hex
from app.services import audit
from app.services.common import bad_request

ALLOWED_TYPES = {
    "application/pdf", "image/png", "image/jpeg", "image/webp", "text/plain", "text/csv", "application/zip",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "application/json",
}

__all__ = ["store", "read", "soft_delete", "sha256_hex"]


class _Backend:
    def __init__(self, root: Path):
        self.root = root

    def _path(self, key: str) -> Path:
        if "/" in key or ".." in key:
            raise ValueError("invalid storage key")
        return self.root / key[:2] / key

    def put(self, key: str, data: bytes) -> None:
        p = self._path(key)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def get(self, key: str) -> bytes:
        return self._path(key).read_bytes()


def _backend() -> _Backend:
    return _Backend(Path(get_settings().document_storage_path))


def store(db: Session, principal, data: bytes, *, filename: str, content_type: str | None, category: str,
          title: str, student_id: uuid.UUID | None = None, admission_id: uuid.UUID | None = None,
          institution_id: uuid.UUID | None = None, is_sensitive: bool = False,
          retain_until: date | None = None) -> m.StudentDocument:
    if len(data) > get_settings().max_upload_bytes:
        raise bad_request("File exceeds the maximum upload size")
    if not data:
        raise bad_request("File is empty")
    content_type = content_type or mimetypes.guess_type(filename)[0] or "application/octet-stream"
    if content_type not in ALLOWED_TYPES:
        raise bad_request(f"File type {content_type} is not permitted")
    if category not in m.DOCUMENT_CATEGORIES:
        raise bad_request("Unknown document category")
    key = secrets.token_hex(20)
    _backend().put(key, encrypt_bytes(data, aad=key.encode()))
    doc = m.StudentDocument(
        student_id=student_id, admission_id=admission_id, institution_id=institution_id, category=category,
        title=title, filename=Path(filename).name[:255], content_type=content_type, size_bytes=len(data),
        storage_key=key, sha256=sha256_hex(data), is_sensitive=is_sensitive or category == "SUPPORT",
        uploaded_by_id=principal.id if principal else None, retain_until=retain_until,
    )
    db.add(doc)
    db.flush()
    audit.record(db, principal, "document.upload", "student_document", doc.id, student_id=student_id,
                 institution_id=institution_id, details={"category": category, "sha256": doc.sha256,
                                                         "size": len(data)})
    return doc


def read(db: Session, principal, doc: m.StudentDocument, purpose: str | None = None) -> bytes:
    if doc.deleted_at:
        raise bad_request("Document has been deleted")
    data = decrypt_bytes(_backend().get(doc.storage_key), aad=doc.storage_key.encode())
    if sha256_hex(data) != doc.sha256:
        raise bad_request("Integrity check failed for this document")
    audit.record(db, principal, "document.download", "student_document", doc.id, student_id=doc.student_id,
                 institution_id=doc.institution_id, purpose=purpose)
    return data


def soft_delete(db: Session, principal, doc: m.StudentDocument, reason: str) -> None:
    """Mark deleted and remove the stored bytes; the metadata row stays for the audit trail."""
    if not reason:
        raise bad_request("A reason is required")
    try:
        _backend()._path(doc.storage_key).unlink(missing_ok=True)
    except ValueError:
        pass
    doc.deleted_at = datetime.now(UTC)
    doc.deletion_reason = reason
    audit.record(db, principal, "document.delete", "student_document", doc.id, student_id=doc.student_id,
                 institution_id=doc.institution_id, details={"reason": reason})
