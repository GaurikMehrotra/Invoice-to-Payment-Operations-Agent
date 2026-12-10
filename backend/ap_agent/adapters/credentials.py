"""Credential vault: integration_core credential models + FernetEncryptionProvider, ciphertext bound to tenant and
credential id via associated data. Implements integration_core.security.CredentialResolver."""

from __future__ import annotations

import json
import uuid

from integration_core.security import (CredentialRef, FernetEncryptionProvider, credential_fingerprint,
                                       derive_fernet_key, dump_credential_secret, parse_credential)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..config import get_settings
from ..models import Credential

_provider: FernetEncryptionProvider | None = None


def encryption_provider() -> FernetEncryptionProvider:
    global _provider
    if _provider is None:
        s = get_settings()
        keys = [k.strip() for k in s.encryption_keys.get_secret_value().split(",") if k.strip()]
        if not keys:
            if not s.is_dev:
                raise RuntimeError("AP_ENCRYPTION_KEYS is required outside development")
            # Development convenience only (documented); derived from the dev JWT secret.
            keys = [derive_fernet_key("ap-agent-dev:" + s.jwt_secret.get_secret_value())]
        _provider = FernetEncryptionProvider(keys)
    return _provider


def _ad(org_id: uuid.UUID, cred_id: uuid.UUID) -> bytes:
    return f"{org_id}:{cred_id}".encode()


async def store_credential(session: AsyncSession, org_id: uuid.UUID, name: str, secret: dict, created_by: str,
                           existing: Credential | None = None) -> Credential:
    model = parse_credential(secret)  # validates kind and shape
    cred_id = existing.id if existing else uuid.uuid4()
    blob = encryption_provider().encrypt(json.dumps(dump_credential_secret(model)).encode(),
                                         associated_data=_ad(org_id, cred_id))
    fp = _fingerprint(model)
    if existing:
        from datetime import UTC, datetime
        existing.ciphertext, existing.fingerprint, existing.kind = blob, fp, model.kind
        existing.rotated_at = datetime.now(UTC)
        return existing
    cred = Credential(id=cred_id, org_id=org_id, name=name, kind=model.kind, ciphertext=blob, fingerprint=fp,
                      created_by=created_by)
    session.add(cred)
    await session.flush()
    return cred


def _fingerprint(model) -> str:
    return credential_fingerprint(model)


class DbCredentialResolver:
    def __init__(self, session: AsyncSession):
        self.session = session

    async def resolve(self, ref: CredentialRef):
        cred = (await self.session.execute(select(Credential).where(
            Credential.id == uuid.UUID(ref.credential_id), Credential.org_id == uuid.UUID(ref.tenant_id)))).scalar_one()
        plain = encryption_provider().decrypt(cred.ciphertext, associated_data=_ad(cred.org_id, cred.id))
        return parse_credential(json.loads(plain))
