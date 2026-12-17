"""Document intake validation and tenant-scoped original-document storage: integration_core LocalObjectStore, or the
S3-compatible store (Supabase Storage etc.) when AP_STORAGE_BACKEND=s3. Both implement integration_core ObjectStore."""

from __future__ import annotations

import hashlib
import io
import re
import unicodedata
import uuid
from dataclasses import dataclass
from pathlib import PurePath

from integration_core import SecurityViolation
from integration_core.storage import LocalObjectStore, ObjectStore

from ..config import get_settings
from ..errors import InvalidInput

# detected type -> (allowed extensions, canonical extension)
ALLOWED = {
    "application/pdf": ({".pdf"}, ".pdf"),
    "image/png": ({".png"}, ".png"),
    "image/jpeg": ({".jpg", ".jpeg"}, ".jpg"),
    "image/tiff": ({".tif", ".tiff"}, ".tif"),
}
DECLARED_ALIASES = {"image/jpg": "image/jpeg", "application/x-pdf": "application/pdf", "image/pjpeg": "image/jpeg"}

_store: ObjectStore | None = None


def build_object_store() -> ObjectStore:
    s = get_settings()
    if s.storage_backend == "s3":
        from ..adapters.s3_store import S3ObjectStore

        sec = lambda v: v.get_secret_value() if v else None  # noqa: E731
        return S3ObjectStore(bucket=s.s3_bucket or "", endpoint_url=s.s3_endpoint_url, region=s.s3_region,
                             access_key_id=sec(s.s3_access_key_id), secret_access_key=sec(s.s3_secret_access_key),
                             prefix=s.s3_prefix)
    return LocalObjectStore(s.storage_root)


def object_store() -> ObjectStore:
    global _store
    if _store is None:
        _store = build_object_store()
    return _store


def sniff(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "application/pdf"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"II*\x00") or data.startswith(b"MM\x00*"):
        return "image/tiff"
    return None


def safe_filename(name: str) -> str:
    base = PurePath(name.replace("\\", "/")).name  # strips any directory components / traversal
    base = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode()
    base = re.sub(r"[^A-Za-z0-9._-]+", "_", base).strip("._") or "document"
    return base[:120]


@dataclass
class ValidatedFile:
    data: bytes
    sha256: str
    detected_mime: str
    extension: str
    original_filename: str
    safe_filename: str
    declared_mime: str | None


def validate_upload(data: bytes, filename: str, declared_mime: str | None) -> ValidatedFile:
    s = get_settings()
    if not data:
        raise InvalidInput("empty file", code="empty_file")
    if len(data) > s.max_upload_bytes:
        raise InvalidInput(f"file exceeds {s.max_upload_bytes // (1024 * 1024)} MB", code="file_too_large")
    detected = sniff(data)
    if detected is None:
        raise InvalidInput("unsupported invoice format: PDF, PNG, JPEG or TIFF only", code="unsupported_format")
    if ".." in filename or "/" in filename or "\\" in filename or "\x00" in filename:
        raise InvalidInput("invalid filename", code="invalid_filename")
    ext = PurePath(filename).suffix.lower()
    allowed_ext, canonical = ALLOWED[detected]
    if ext not in allowed_ext:
        raise InvalidInput(f"extension {ext or '(none)'} does not match detected type {detected}",
                           code="extension_mismatch")
    if declared_mime:
        d = DECLARED_ALIASES.get(declared_mime.lower(), declared_mime.lower()).split(";")[0].strip()
        if d not in ("application/octet-stream", detected):
            raise InvalidInput(f"declared MIME type {declared_mime} does not match file signature {detected}",
                               code="mime_mismatch")
    return ValidatedFile(data=data, sha256=hashlib.sha256(data).hexdigest(), detected_mime=detected, extension=canonical,
                         original_filename=filename[:255], safe_filename=safe_filename(filename),
                         declared_mime=declared_mime)


def put_original(org_id: uuid.UUID, vf: ValidatedFile) -> str:
    try:
        key, size, digest = object_store().put(str(org_id), io.BytesIO(vf.data), suffix=vf.extension,
                                               max_bytes=get_settings().max_upload_bytes)
    except SecurityViolation as e:
        raise InvalidInput(str(e), code="storage_rejected") from e
    if digest != vf.sha256 or size != len(vf.data):
        raise InvalidInput("stored content hash mismatch", code="integrity_error")
    return key


def read_original(org_id: uuid.UUID, key: str, expected_sha256: str) -> bytes:
    with object_store().open(str(org_id), key) as fh:
        data = fh.read()
    if hashlib.sha256(data).hexdigest() != expected_sha256:
        raise InvalidInput("stored document failed integrity check", code="integrity_error")
    return data
