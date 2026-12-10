"""Supplier master, purchase orders, goods receipts (three-way-match reference data)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, CheckConstraint, Date, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, Qty, created_at, org_fk, pk, tenant_table, updated_at


class Supplier(Base):
    __tablename__ = tenant_table("suppliers")
    __table_args__ = (UniqueConstraint("org_id", "code"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    code: Mapped[str] = mapped_column(String(40))
    name: Mapped[str] = mapped_column(String(200))
    legal_name: Mapped[str | None] = mapped_column(String(200))
    country: Mapped[str | None] = mapped_column(String(2))
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | inactive
    is_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    blocked_reason: Mapped[str | None] = mapped_column(Text)
    # verified only by a human or a trusted master-data sync, never by AI recognition of a name.
    verification_status: Mapped[str] = mapped_column(String(20), default="unverified")  # verified | unverified | rejected
    verified_by: Mapped[str | None] = mapped_column(String(120))
    default_currency: Mapped[str] = mapped_column(String(3))
    allowed_currencies: Mapped[list[str]] = mapped_column(ARRAY(String(3)), default=list)
    payment_terms_days: Mapped[int] = mapped_column(Integer, default=30)
    # Opaque beneficiary reference in the finance system. Never raw bank details.
    beneficiary_ref: Mapped[str | None] = mapped_column(String(64))
    remit_email: Mapped[str | None] = mapped_column(String(320))
    source_system: Mapped[str] = mapped_column(String(40), default="manual")
    external_id: Mapped[str | None] = mapped_column(String(120))
    content_hash: Mapped[str | None] = mapped_column(String(64))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
    identifiers: Mapped[list["SupplierIdentifier"]] = relationship(back_populates="supplier", lazy="selectin",
                                                                    cascade="all, delete-orphan")


class SupplierIdentifier(Base):
    """Tax IDs, registration numbers, ERP ids and known trading-name aliases (normalized)."""

    __tablename__ = tenant_table("supplier_identifiers")
    __table_args__ = (UniqueConstraint("org_id", "id_type", "value_normalized"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id", ondelete="CASCADE"), index=True)
    id_type: Mapped[str] = mapped_column(String(20))  # tax_id | registration | erp_id | alias
    value: Mapped[str] = mapped_column(String(200))
    value_normalized: Mapped[str] = mapped_column(String(200))
    supplier: Mapped[Supplier] = relationship(back_populates="identifiers")


class PurchaseOrder(Base):
    __tablename__ = tenant_table("purchase_orders")
    __table_args__ = (UniqueConstraint("org_id", "po_number"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    po_number: Mapped[str] = mapped_column(String(64))
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"), index=True)
    currency: Mapped[str] = mapped_column(String(3))
    status: Mapped[str] = mapped_column(String(24), default="open")  # open | partially_received | received | closed | cancelled
    order_date: Mapped[date] = mapped_column(Date)
    buyer: Mapped[str | None] = mapped_column(String(120))
    bill_to_entity: Mapped[str | None] = mapped_column(String(200))
    total_amount: Mapped[Decimal] = mapped_column(default=Decimal("0"))
    source_system: Mapped[str] = mapped_column(String(40), default="manual")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
    lines: Mapped[list["POLine"]] = relationship(back_populates="po", lazy="selectin", order_by="POLine.line_no",
                                                 cascade="all, delete-orphan")


class POLine(Base):
    __tablename__ = tenant_table("po_lines")
    __table_args__ = (UniqueConstraint("po_id", "line_no"), CheckConstraint("quantity > 0", name="qty_positive"))
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    po_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("purchase_orders.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    sku: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[Decimal] = mapped_column(Qty)
    unit: Mapped[str] = mapped_column(String(20), default="EA")
    unit_price: Mapped[Decimal] = mapped_column()
    tax_rate: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    # Quantity already committed by invoices that reached payment instruction (maintained transactionally).
    invoiced_quantity: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | closed | cancelled
    po: Mapped[PurchaseOrder] = relationship(back_populates="lines")


class GoodsReceipt(Base):
    __tablename__ = tenant_table("goods_receipts")
    __table_args__ = (UniqueConstraint("org_id", "gr_number"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    gr_number: Mapped[str] = mapped_column(String(64))
    po_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("purchase_orders.id"), index=True)
    receipt_date: Mapped[date] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="posted")  # posted | cancelled
    received_by: Mapped[str | None] = mapped_column(String(120))
    notes: Mapped[str | None] = mapped_column(Text)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = created_at()
    lines: Mapped[list["GRLine"]] = relationship(back_populates="receipt", lazy="selectin", cascade="all, delete-orphan")


class GRLine(Base):
    __tablename__ = tenant_table("gr_lines")
    __table_args__ = (UniqueConstraint("receipt_id", "po_line_id"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    receipt_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("goods_receipts.id", ondelete="CASCADE"), index=True)
    po_line_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("po_lines.id"), index=True)
    quantity_received: Mapped[Decimal] = mapped_column(Qty)
    quantity_returned: Mapped[Decimal] = mapped_column(Qty, default=Decimal("0"))
    receipt: Mapped[GoodsReceipt] = relationship(back_populates="lines")
