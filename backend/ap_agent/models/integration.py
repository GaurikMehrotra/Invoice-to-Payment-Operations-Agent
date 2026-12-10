"""Integration connections, encrypted credentials and the durable stores behind integration-core protocols."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, LargeBinary, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, created_at, org_fk, pk, tenant_table, updated_at


class Credential(Base):
    """Encrypted secret (FernetEncryptionProvider, associated data = "<org_id>:<credential_id>")."""

    __tablename__ = tenant_table("credentials")
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120))
    kind: Mapped[str] = mapped_column(String(40))  # api_key | oauth2_client_credentials | basic | hmac_secret ...
    ciphertext: Mapped[bytes] = mapped_column(LargeBinary)
    fingerprint: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[str] = mapped_column(String(120))
    rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()


class IntegrationConnection(Base):
    __tablename__ = tenant_table("integration_connections")
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120))
    purpose: Mapped[str] = mapped_column(String(40))  # supplier_master | purchase_orders | goods_receipts | finance_target
    connector_type: Mapped[str] = mapped_column(String(60))  # an integration_core registry type
    config: Mapped[dict] = mapped_column(default=dict)  # non-secret, validated by the connector's config_model
    mapping: Mapped[dict | None] = mapped_column()  # integration_core MappingSpec JSON
    credential_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("credentials.id"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    last_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_sync_status: Mapped[str | None] = mapped_column(String(30))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class SyncRun(Base):
    __tablename__ = tenant_table("sync_runs")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration_connections.id", ondelete="CASCADE"))
    entity: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20))
    stats: Mapped[dict] = mapped_column(default=dict)
    reconciliation: Mapped[dict | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime] = created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class IdempotencyRecord(Base):
    """Durable integration_core IdempotencyStore: claim = INSERT ... ON CONFLICT DO NOTHING."""

    __tablename__ = "idempotency_records"
    key: Mapped[str] = mapped_column(String(200), primary_key=True)
    org_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(20), default="claimed")  # claimed | completed
    result: Mapped[dict | None] = mapped_column()
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class RecordStateRow(Base):
    __tablename__ = tenant_table("record_states")
    __table_args__ = (UniqueConstraint("connection_id", "entity", "external_id"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    connection_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("integration_connections.id", ondelete="CASCADE"))
    entity: Mapped[str] = mapped_column(String(60))
    external_id: Mapped[str] = mapped_column(String(200))
    target_key: Mapped[str] = mapped_column(String(200))
    content_hash: Mapped[str] = mapped_column(String(64))
    baseline: Mapped[dict] = mapped_column(default=dict)
    source_updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at()


class SyncCursor(Base):
    __tablename__ = tenant_table("sync_cursors")
    __table_args__ = (UniqueConstraint("org_id", "scope"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    scope: Mapped[str] = mapped_column(String(200))
    cursor: Mapped[dict] = mapped_column()
    updated_at: Mapped[datetime] = updated_at()


class DeadLetterRow(Base):
    __tablename__ = tenant_table("dead_letters")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    job_ref: Mapped[str] = mapped_column(String(120))
    record_ref: Mapped[str] = mapped_column(String(200))
    external_id: Mapped[str | None] = mapped_column(String(200))
    error: Mapped[dict] = mapped_column()
    attempts: Mapped[int] = mapped_column(Integer)
    replay_eligible: Mapped[bool] = mapped_column(Boolean)
    replay_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | replayed | discarded
    payload: Mapped[dict | None] = mapped_column()
    created_at: Mapped[datetime] = created_at()
