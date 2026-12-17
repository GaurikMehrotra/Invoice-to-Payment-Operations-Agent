"""S3-compatible object store (Supabase Storage, Cloudflare R2, AWS S3, MinIO) implementing the documented
integration_core.storage.ObjectStore protocol: `put(tenant, stream, suffix, max_bytes)`, `open(tenant, key)`,
`delete(tenant, key)`.

Keys keep LocalObjectStore's format `<tenant>/<uuid><suffix>`, so switching backends needs no data model change.
Tenant isolation is checked on every call: a key must sit directly under the caller's tenant prefix. The SHA-256 of
every upload is returned to the caller and stored with the document; the application re-hashes on every read
(services/storage.read_original), so a corrupted object is detected. Credentials come from the environment only.
"""

from __future__ import annotations

import hashlib
import io
import re
import uuid
from typing import BinaryIO

from integration_core import SecurityViolation

_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$")
_SUFFIX = re.compile(r"^\.[a-z0-9]{1,8}$")


class S3ObjectStore:
    def __init__(self, *, bucket: str, endpoint_url: str | None, region: str | None, access_key_id: str | None,
                 secret_access_key: str | None, prefix: str = "", client=None):
        if not bucket:
            raise ValueError("AP_S3_BUCKET is required for the s3 storage backend")
        self.bucket = bucket
        self.prefix = prefix.strip("/")
        if client is None:
            import boto3
            from botocore.config import Config

            client = boto3.client(
                "s3", endpoint_url=endpoint_url or None, region_name=region or None,
                aws_access_key_id=access_key_id, aws_secret_access_key=secret_access_key,
                config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 3, "mode": "standard"},
                              connect_timeout=10, read_timeout=60,
                              # S3-compatible services do not all accept the SDK's default extra checksums
                              request_checksum_calculation="when_required",
                              response_checksum_validation="when_required"))
        self.client = client

    def _object_name(self, tenant_id: str, key: str) -> str:
        parts = key.split("/")
        if len(parts) != 2 or parts[0] != tenant_id or not all(_SEGMENT.match(p) for p in parts):
            raise SecurityViolation("Object key does not belong to this tenant")
        return f"{self.prefix}/{key}" if self.prefix else key

    def put(self, tenant_id: str, stream: BinaryIO, *, suffix: str = "", max_bytes: int | None = None) -> tuple[str, int, str]:
        if not _SEGMENT.match(tenant_id) or (suffix and not _SUFFIX.match(suffix)):
            raise SecurityViolation("Invalid tenant or suffix")
        buf, h, size = io.BytesIO(), hashlib.sha256(), 0
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if max_bytes is not None and size > max_bytes:
                raise SecurityViolation(f"File exceeds the {max_bytes // (1024 * 1024)} MB limit")
            h.update(chunk)
            buf.write(chunk)
        key = f"{tenant_id}/{uuid.uuid4().hex}{suffix}"
        self.client.put_object(Bucket=self.bucket, Key=self._object_name(tenant_id, key), Body=buf.getvalue(),
                               ContentType="application/octet-stream")
        return key, size, h.hexdigest()

    def open(self, tenant_id: str, key: str) -> BinaryIO:
        from botocore.exceptions import ClientError

        try:
            obj = self.client.get_object(Bucket=self.bucket, Key=self._object_name(tenant_id, key))
        except ClientError as e:
            if e.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise FileNotFoundError(key) from None
            raise
        return io.BytesIO(obj["Body"].read())

    def delete(self, tenant_id: str, key: str) -> None:
        self.client.delete_object(Bucket=self.bucket, Key=self._object_name(tenant_id, key))
