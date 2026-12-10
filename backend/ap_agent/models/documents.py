"""Original documents (immutable), page text/layout, intake channels."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import BigInteger, Boolean, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, created_at, org_fk, pk, tenant_table


class Document(Base):
    """The original file exactly as received. Rows are immutable except scan fields (enforced by trigger)."""

    __tablename__ = tenant_table("documents")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    sha256: Mapped[str] = mapped_column(String(64), index=True)
    original_filename: Mapped[str] = mapped_column(String(255))
    safe_filename: Mapped[str] = mapped_column(String(255))
    extension: Mapped[str] = mapped_column(String(10))
    declared_mime: Mapped[str | None] = mapped_column(String(120))
    detected_mime: Mapped[str] = mapped_column(String(120))
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    storage_key: Mapped[str] = mapped_column(String(300))
    channel: Mapped[str] = mapped_column(String(20))  # upload | mailbox | webhook | demo
    channel_ref: Mapped[str | None] = mapped_column(String(300))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    uploaded_by_label: Mapped[str] = mapped_column(String(200))
    # pending | clean | infected | unavailable | error
    scan_status: Mapped[str] = mapped_column(String(20), default="pending")
    scan_engine: Mapped[str | None] = mapped_column(String(60))
    scan_detail: Mapped[str | None] = mapped_column(Text)
    scanned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    page_count: Mapped[int | None] = mapped_column(Integer)
    duplicate_of_document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at: Mapped[datetime] = created_at()


class DocumentPage(Base):
    """Normalized text and word boxes per page; the store against which evidence references are verified."""

    __tablename__ = tenant_table("document_pages")
    __table_args__ = (UniqueConstraint("document_id", "page_no"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"), index=True)
    page_no: Mapped[int] = mapped_column(Integer)  # 1-based
    width: Mapped[float] = mapped_column()
    height: Mapped[float] = mapped_column()
    text_method: Mapped[str] = mapped_column(String(20))  # pdf_text | ocr_tesseract | none
    ocr_confidence: Mapped[float | None] = mapped_column()
    text: Mapped[str] = mapped_column(Text)
    # [[text, x0, top, x1, bottom, conf], ...] in page units (points for PDFs, pixels for images)
    words: Mapped[list] = mapped_column(default=list)
    lines: Mapped[list] = mapped_column(default=list)  # [[line_text, x0, top, x1, bottom, [word_idx...]], ...]
    created_at: Mapped[datetime] = created_at()


class MailboxMessage(Base):
    __tablename__ = tenant_table("mailbox_messages")
    __table_args__ = (UniqueConstraint("org_id", "message_id"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    message_id: Mapped[str] = mapped_column(String(300))
    from_address: Mapped[str] = mapped_column(String(320))
    subject: Mapped[str] = mapped_column(String(500), default="")
    attachment_count: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(20))  # ingested | rejected | no_attachments
    detail: Mapped[str | None] = mapped_column(Text)
    received_at: Mapped[datetime] = created_at()


class WebhookEndpoint(Base):
    __tablename__ = tenant_table("webhook_endpoints")
    __table_args__ = (UniqueConstraint("org_id", "name"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    name: Mapped[str] = mapped_column(String(120))
    # HMAC secret lives in the encrypted credentials table.
    credential_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("credentials.id"))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    tolerance_seconds: Mapped[int] = mapped_column(Integer, default=300)
    created_at: Mapped[datetime] = created_at()


class WebhookDelivery(Base):
    """Replay protection: (endpoint, event_id) is unique."""

    __tablename__ = tenant_table("webhook_deliveries")
    __table_args__ = (UniqueConstraint("endpoint_id", "event_id"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    endpoint_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("webhook_endpoints.id", ondelete="CASCADE"))
    event_id: Mapped[str] = mapped_column(String(200))
    event_type: Mapped[str] = mapped_column(String(120))
    status: Mapped[str] = mapped_column(String(20))
    detail: Mapped[str | None] = mapped_column(Text)
    document_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("documents.id"))
    received_at: Mapped[datetime] = created_at()
