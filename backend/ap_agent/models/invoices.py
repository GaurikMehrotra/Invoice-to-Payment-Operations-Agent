"""Invoices, versions, extraction runs/fields/corrections, duplicates, validation, matching, exceptions."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import Boolean, Date, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .base import Base, Qty, created_at, org_fk, pk, tenant_table, updated_at


class Invoice(Base):
    """Current normalized view of an invoice. Financial history lives in invoice_versions."""

    __tablename__ = tenant_table("invoices")
    __table_args__ = (Index("ix_invoices_org_state", "org_id", "state"),
                      Index("ix_invoices_dupe", "org_id", "supplier_id", "invoice_number_norm"))
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    reference: Mapped[str] = mapped_column(String(24))  # human-friendly, e.g. INV-000123
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"), index=True)
    state: Mapped[str] = mapped_column(String(40), default="received")
    current_version: Mapped[int] = mapped_column(Integer, default=0)
    content_hash: Mapped[str | None] = mapped_column(String(64))  # hash of the material financial fields
    supplier_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("suppliers.id"), index=True)
    supplier_name: Mapped[str | None] = mapped_column(String(200))
    supplier_tax_id: Mapped[str | None] = mapped_column(String(64))
    invoice_number: Mapped[str | None] = mapped_column(String(64))
    invoice_number_norm: Mapped[str | None] = mapped_column(String(64))
    po_number: Mapped[str | None] = mapped_column(String(64))
    po_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("purchase_orders.id"))
    billing_entity: Mapped[str | None] = mapped_column(String(200))
    invoice_date: Mapped[date | None] = mapped_column(Date)
    due_date: Mapped[date | None] = mapped_column(Date)
    payment_terms: Mapped[str | None] = mapped_column(String(120))
    currency: Mapped[str | None] = mapped_column(String(3))
    subtotal: Mapped[Decimal | None] = mapped_column()
    discount_total: Mapped[Decimal | None] = mapped_column()
    shipping_total: Mapped[Decimal | None] = mapped_column()
    tax_total: Mapped[Decimal | None] = mapped_column()
    grand_total: Mapped[Decimal | None] = mapped_column()
    risk_level: Mapped[str] = mapped_column(String(10), default="unknown")  # low | medium | high | unknown
    risk_flags: Mapped[list] = mapped_column(default=list)
    duplicate_status: Mapped[str] = mapped_column(String(24), default="unchecked")
    match_status: Mapped[str] = mapped_column(String(24), default="unmatched")
    extraction_confidence: Mapped[float | None] = mapped_column()
    channel: Mapped[str] = mapped_column(String(20))
    uploaded_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    received_at: Mapped[datetime] = created_at()
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = updated_at()
    lines: Mapped[list["InvoiceLine"]] = relationship(back_populates="invoice", lazy="selectin",
                                                      order_by="InvoiceLine.line_no", cascade="all, delete-orphan")


class InvoiceLine(Base):
    __tablename__ = tenant_table("invoice_lines")
    __table_args__ = (UniqueConstraint("invoice_id", "line_no"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    line_no: Mapped[int] = mapped_column(Integer)
    sku: Mapped[str | None] = mapped_column(String(64))
    description: Mapped[str | None] = mapped_column(String(500))
    quantity: Mapped[Decimal | None] = mapped_column(Qty)
    unit: Mapped[str | None] = mapped_column(String(20))
    unit_price: Mapped[Decimal | None] = mapped_column()
    discount: Mapped[Decimal | None] = mapped_column()
    tax_rate: Mapped[Decimal | None] = mapped_column(Qty)
    tax_amount: Mapped[Decimal | None] = mapped_column()
    line_total: Mapped[Decimal | None] = mapped_column()
    po_line_ref: Mapped[str | None] = mapped_column(String(64))
    invoice: Mapped[Invoice] = relationship(back_populates="lines")


class InvoiceVersion(Base):
    """Immutable snapshot of material financial fields; approvals bind to (version_no, content_hash)."""

    __tablename__ = tenant_table("invoice_versions")
    __table_args__ = (UniqueConstraint("invoice_id", "version_no"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    version_no: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    snapshot: Mapped[dict] = mapped_column()
    reason: Mapped[str] = mapped_column(String(60))  # extraction | correction | reprocess
    created_by: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = created_at()


class ExtractionRun(Base):
    __tablename__ = tenant_table("extraction_runs")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id"))
    status: Mapped[str] = mapped_column(String(20))  # running | succeeded | failed
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(20))  # live_model | demo_deterministic
    text_methods: Mapped[list] = mapped_column(default=list)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    # The original model output exactly as validated, kept separately from corrections.
    raw_output: Mapped[dict | None] = mapped_column()
    evidence_check: Mapped[dict | None] = mapped_column()
    error: Mapped[str | None] = mapped_column(Text)
    duration_ms: Mapped[float | None] = mapped_column()
    started_at: Mapped[datetime] = created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ExtractedField(Base):
    __tablename__ = tenant_table("extracted_fields")
    __table_args__ = (UniqueConstraint("run_id", "field_path"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("extraction_runs.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    field_path: Mapped[str] = mapped_column(String(80))  # header.grand_total | lines[0].quantity
    value: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(default=0.0)
    is_missing: Mapped[bool] = mapped_column(Boolean, default=False)
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list | None] = mapped_column()  # [x0, top, x1, bottom] in page units
    source_text: Mapped[str | None] = mapped_column(Text)
    evidence_ref: Mapped[str | None] = mapped_column(String(80))  # doc:<id>:p<page>:l<line>
    evidence_verified: Mapped[bool] = mapped_column(Boolean, default=False)
    method: Mapped[str] = mapped_column(String(40))  # pdf_text+model | ocr+model | demo_rules
    needs_review: Mapped[bool] = mapped_column(Boolean, default=False)


class ExtractionCorrection(Base):
    """Operator correction; the original extracted value is never overwritten."""

    __tablename__ = tenant_table("extraction_corrections")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    field_path: Mapped[str] = mapped_column(String(80))
    previous_value: Mapped[str | None] = mapped_column(Text)
    new_value: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str] = mapped_column(Text)
    corrected_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    resulting_version: Mapped[int] = mapped_column(Integer)
    created_at: Mapped[datetime] = created_at()


class PayableKey(Base):
    """Definitive duplicate business key. One payable invoice per (supplier, invoice number, billing entity)."""

    __tablename__ = tenant_table("payable_keys")
    __table_args__ = (UniqueConstraint("org_id", "supplier_id", "invoice_number_norm", "billing_entity_norm"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    supplier_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("suppliers.id"))
    invoice_number_norm: Mapped[str] = mapped_column(String(64))
    billing_entity_norm: Mapped[str] = mapped_column(String(200), default="")
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), unique=True)
    created_at: Mapped[datetime] = created_at()


class DuplicateCandidate(Base):
    __tablename__ = tenant_table("duplicate_candidates")
    __table_args__ = (UniqueConstraint("invoice_id", "candidate_invoice_id"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    candidate_invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    score: Mapped[float] = mapped_column()
    classification: Mapped[str] = mapped_column(String(24))  # confirmed_duplicate | potential_duplicate | requires_review
    signals: Mapped[list] = mapped_column(default=list)
    review_status: Mapped[str] = mapped_column(String(20), default="open")  # open | confirmed | dismissed
    reviewed_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    review_note: Mapped[str | None] = mapped_column(Text)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()


class ValidationRun(Base):
    __tablename__ = tenant_table("validation_runs")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    invoice_version: Mapped[int] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean)
    rounding_policy: Mapped[dict] = mapped_column()  # persisted with every evaluation
    tax_policy: Mapped[dict] = mapped_column()
    summary: Mapped[dict] = mapped_column(default=dict)
    created_at: Mapped[datetime] = created_at()


class ValidationResult(Base):
    __tablename__ = tenant_table("validation_results")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("validation_runs.id", ondelete="CASCADE"), index=True)
    check_code: Mapped[str] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(10))  # pass | fail | warn | skip
    severity: Mapped[str] = mapped_column(String(10))
    line_no: Mapped[int | None] = mapped_column(Integer)
    message: Mapped[str] = mapped_column(Text)
    expected: Mapped[str | None] = mapped_column(String(120))
    actual: Mapped[str | None] = mapped_column(String(120))
    difference: Mapped[str | None] = mapped_column(String(120))
    calculation: Mapped[str | None] = mapped_column(Text)
    evidence: Mapped[list] = mapped_column(default=list)


class MatchRun(Base):
    __tablename__ = tenant_table("match_runs")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    invoice_version: Mapped[int] = mapped_column(Integer)
    po_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("purchase_orders.id"))
    status: Mapped[str] = mapped_column(String(24))  # matched | matched_with_variance | mismatch | no_po | po_not_found
    tolerance_policy: Mapped[dict] = mapped_column()
    totals: Mapped[dict] = mapped_column(default=dict)
    explanation: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = created_at()
    lines: Mapped[list["MatchLine"]] = relationship(lazy="selectin", order_by="MatchLine.invoice_line_no",
                                                    cascade="all, delete-orphan")


class MatchLine(Base):
    """Line-level PO + goods-receipt (three-way) match result."""

    __tablename__ = tenant_table("match_lines")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("match_runs.id", ondelete="CASCADE"), index=True)
    invoice_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("invoice_lines.id", ondelete="SET NULL"))
    invoice_line_no: Mapped[int] = mapped_column(Integer)
    po_line_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("po_lines.id"))
    po_line_no: Mapped[int | None] = mapped_column(Integer)
    match_basis: Mapped[str] = mapped_column(String(30))  # po_line_ref | sku | description_exact | unmatched
    ordered_qty: Mapped[Decimal | None] = mapped_column(Qty)
    received_qty: Mapped[Decimal | None] = mapped_column(Qty)
    previously_invoiced_qty: Mapped[Decimal | None] = mapped_column(Qty)
    remaining_invoiceable_qty: Mapped[Decimal | None] = mapped_column(Qty)
    remaining_receivable_qty: Mapped[Decimal | None] = mapped_column(Qty)
    invoice_qty: Mapped[Decimal | None] = mapped_column(Qty)
    matched_qty: Mapped[Decimal | None] = mapped_column(Qty)
    expected_price: Mapped[Decimal | None] = mapped_column()
    actual_price: Mapped[Decimal | None] = mapped_column()
    price_variance: Mapped[Decimal | None] = mapped_column()
    price_variance_pct: Mapped[Decimal | None] = mapped_column(Qty)
    amount_variance: Mapped[Decimal | None] = mapped_column()
    tolerance_applied: Mapped[dict] = mapped_column(default=dict)
    receipt_status: Mapped[str] = mapped_column(String(24))  # fully_received | partially_received | not_received
    status: Mapped[str] = mapped_column(String(30))
    ai_suggestion: Mapped[dict | None] = mapped_column()  # advisory only; never used for the decision
    evidence: Mapped[list] = mapped_column(default=list)


class InvoiceException(Base):
    __tablename__ = tenant_table("exceptions")
    __table_args__ = (
        Index("uq_exceptions_open_dedupe", "invoice_id", "category", "dedupe_key", unique=True,
              postgresql_where=text("status <> 'resolved'")),
        Index("ix_exceptions_org_status", "org_id", "status"),
    )
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    invoice_line_no: Mapped[int | None] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(40))
    severity: Mapped[str] = mapped_column(String(10))  # low | medium | high | critical
    blocking: Mapped[bool] = mapped_column(Boolean, default=True)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | info_requested | resolved | reopened
    source: Mapped[str] = mapped_column(String(20))  # validation | matching | duplicate | scan | extraction | finance | manual
    dedupe_key: Mapped[str] = mapped_column(String(120), default="")
    title: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text)
    deterministic_result: Mapped[dict] = mapped_column(default=dict)
    recommended_action: Mapped[str] = mapped_column(Text, default="")
    resolution_note: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()
    evidence: Mapped[list["ExceptionEvidence"]] = relationship(lazy="selectin", cascade="all, delete-orphan")


class ExceptionEvidence(Base):
    __tablename__ = tenant_table("exception_evidence")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    exception_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exceptions.id", ondelete="CASCADE"), index=True)
    ref: Mapped[str] = mapped_column(String(120))  # e.g. inv:header.grand_total, po:PO-1001:l2, gr:GR-7:l2, doc:<id>:p1:l14
    source_type: Mapped[str] = mapped_column(String(30))
    label: Mapped[str] = mapped_column(String(200))
    value: Mapped[str | None] = mapped_column(Text)
    page_no: Mapped[int | None] = mapped_column(Integer)
    bbox: Mapped[list | None] = mapped_column()


class ExceptionEvent(Base):
    """Append-only history of exception reviews, notes, resolutions and reopenings."""

    __tablename__ = tenant_table("exception_events")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    exception_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("exceptions.id", ondelete="CASCADE"), index=True)
    action: Mapped[str] = mapped_column(String(30))  # created | note | request_info | resolve | reopen | route_approval
    from_status: Mapped[str | None] = mapped_column(String(20))
    to_status: Mapped[str | None] = mapped_column(String(20))
    actor_id: Mapped[str] = mapped_column(String(120))
    actor_type: Mapped[str] = mapped_column(String(20))
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()


class AIExplanation(Base):
    """Draft, evidence-grounded AI explanation. Drafts never change exception status or financial results."""

    __tablename__ = tenant_table("ai_explanations")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    exception_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("exceptions.id", ondelete="CASCADE"))
    status: Mapped[str] = mapped_column(String(20), default="draft")  # draft | superseded
    kind: Mapped[str] = mapped_column(String(30))  # exception_summary | investigation | classification
    content: Mapped[dict] = mapped_column()
    cited_refs: Mapped[list] = mapped_column(default=list)
    rejected_refs: Mapped[list] = mapped_column(default=list)
    abstained: Mapped[bool] = mapped_column(Boolean, default=False)
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(20))
    created_by: Mapped[str] = mapped_column(String(120))
    created_at: Mapped[datetime] = created_at()
