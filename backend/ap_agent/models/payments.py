"""Simulated payment instructions and the simulated finance system's own persistence. NO MONEY IS EVER MOVED."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Date, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, created_at, org_fk, pk, tenant_table, updated_at


class PaymentInstruction(Base):
    __tablename__ = tenant_table("payment_instructions")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    reference: Mapped[str] = mapped_column(String(32))
    # One instruction per invoice ever: database-enforced financial idempotency.
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id"), unique=True)
    invoice_version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    approval_request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("approval_requests.id"))
    approver_ids: Mapped[list[str]] = mapped_column(ARRAY(String(64)))
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"))
    beneficiary_ref: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column()
    requested_execution_date: Mapped[date | None] = mapped_column(Date)
    # prepared | pending_submission | submitted | acknowledged | failed | cancelled
    status: Mapped[str] = mapped_column(String(24), default="prepared")
    idempotency_key: Mapped[str] = mapped_column(String(120), unique=True)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    external_ref: Mapped[str | None] = mapped_column(String(64))
    simulated: Mapped[bool] = mapped_column(default=True)
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class FinanceSubmission(Base):
    """Each attempt to send an instruction to the simulated finance target, with its response."""

    __tablename__ = tenant_table("finance_submissions")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    instruction_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("payment_instructions.id"), index=True)
    attempt: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(20))  # acknowledged | replayed | transient_error | rejected
    status_code: Mapped[int | None] = mapped_column(Integer)
    response: Mapped[dict] = mapped_column(default=dict)
    error_category: Mapped[str | None] = mapped_column(String(30))
    duration_ms: Mapped[float] = mapped_column(default=0)
    created_at: Mapped[datetime] = created_at()


class SimulatedLedgerEntry(Base):
    """The simulated finance system's own book of payment instructions (deduplicated by idempotency key)."""

    __tablename__ = tenant_table("simulated_ledger_entries")
    __table_args__ = (UniqueConstraint("org_id", "idempotency_key"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    external_ref: Mapped[str] = mapped_column(String(64), unique=True)
    idempotency_key: Mapped[str] = mapped_column(String(120))
    instruction_reference: Mapped[str] = mapped_column(String(32))
    supplier_code: Mapped[str] = mapped_column(String(40))
    beneficiary_ref: Mapped[str] = mapped_column(String(64))
    currency: Mapped[str] = mapped_column(String(3))
    amount: Mapped[Decimal] = mapped_column()
    status: Mapped[str] = mapped_column(String(20), default="queued_simulated")
    payload: Mapped[dict] = mapped_column()
    note: Mapped[str] = mapped_column(Text, default="SIMULATED PAYMENT — NO MONEY TRANSFERRED")
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
