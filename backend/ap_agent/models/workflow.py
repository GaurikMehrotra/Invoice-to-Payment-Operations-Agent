"""Workflow instances/events, task queue, agent runs, approvals."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, created_at, org_fk, pk, tenant_table, updated_at


class WorkflowInstance(Base):
    """Authoritative business state for one invoice. Changed only by services.workflow.transition()."""

    __tablename__ = tenant_table("workflow_instances")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), unique=True)
    state: Mapped[str] = mapped_column(String(40))
    lock_version: Mapped[int] = mapped_column(Integer, default=0)  # optimistic concurrency
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    deadline_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    waiting_on: Mapped[str | None] = mapped_column(String(30))  # worker | human_review | human_approval | none
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class WorkflowEvent(Base):
    """Append-only (immutability trigger) transition history."""

    __tablename__ = tenant_table("workflow_events")
    __table_args__ = (Index("ix_workflow_events_invoice", "invoice_id", "seq"),)
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    seq: Mapped[int] = mapped_column(Integer)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    from_state: Mapped[str | None] = mapped_column(String(40))
    to_state: Mapped[str] = mapped_column(String(40))
    trigger: Mapped[str] = mapped_column(String(60))
    reason: Mapped[str] = mapped_column(Text, default="")
    actor_id: Mapped[str] = mapped_column(String(120))
    actor_type: Mapped[str] = mapped_column(String(20))  # user | system | agent | worker
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    evidence_refs: Mapped[list] = mapped_column(default=list)
    created_at: Mapped[datetime] = created_at()


class Task(Base):
    """Transactional PostgreSQL task queue (FOR UPDATE SKIP LOCKED + leases). Not tenant-RLS'd: the worker is system."""

    __tablename__ = "tasks"
    __table_args__ = (
        Index("ix_tasks_ready", "status", "run_at"),
        Index("uq_tasks_dedupe_active", "dedupe_key", unique=True,
              postgresql_where=text("status IN ('queued','running') AND dedupe_key IS NOT NULL")),
    )
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(40))
    payload: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | done | failed | dead
    dedupe_key: Mapped[str | None] = mapped_column(String(200))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    run_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=text("now()"))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    locked_by: Mapped[str | None] = mapped_column(String(80))
    last_error: Mapped[str | None] = mapped_column(Text)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class AgentRun(Base):
    """Bounded investigation graph run with persistent per-node checkpoints."""

    __tablename__ = tenant_table("agent_runs")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    graph: Mapped[str] = mapped_column(String(40), default="investigation")
    status: Mapped[str] = mapped_column(String(24))  # running | interrupted_for_human | completed | failed
    current_node: Mapped[str | None] = mapped_column(String(60))
    step_count: Mapped[int] = mapped_column(Integer, default=0)
    max_steps: Mapped[int] = mapped_column(Integer, default=12)
    checkpoint: Mapped[dict] = mapped_column(default=dict)
    trigger: Mapped[str] = mapped_column(String(60))
    requested_by: Mapped[str] = mapped_column(String(120))
    question: Mapped[str | None] = mapped_column(Text)
    error: Mapped[str | None] = mapped_column(Text)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    started_at: Mapped[datetime] = created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentStep(Base):
    __tablename__ = tenant_table("agent_steps")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    run_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("agent_runs.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(60))
    tool: Mapped[str | None] = mapped_column(String(60))
    status: Mapped[str] = mapped_column(String(20))
    summary: Mapped[str] = mapped_column(Text, default="")
    output: Mapped[dict] = mapped_column(default=dict)
    duration_ms: Mapped[float] = mapped_column(default=0)
    created_at: Mapped[datetime] = created_at()


class ApprovalRequest(Base):
    __tablename__ = tenant_table("approval_requests")
    __table_args__ = (
        Index("uq_approval_requests_active", "invoice_id", unique=True,
              postgresql_where=text("status IN ('pending','on_hold')")),
    )
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"), index=True)
    invoice_version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    amount: Mapped[Decimal] = mapped_column()
    currency: Mapped[str] = mapped_column(String(3))
    policy_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("approval_policies.id"))
    policy_snapshot: Mapped[dict] = mapped_column()
    required_approvals: Mapped[int] = mapped_column(Integer)
    approver_roles: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    # pending | on_hold | approved | rejected | changes_requested | expired | invalidated | cancelled
    status: Mapped[str] = mapped_column(String(24), default="pending")
    requested_by_id: Mapped[str] = mapped_column(String(120))
    requested_by_type: Mapped[str] = mapped_column(String(20))
    request_note: Mapped[str] = mapped_column(Text, default="")
    risk_summary: Mapped[dict] = mapped_column(default=dict)
    idempotency_key: Mapped[str | None] = mapped_column(String(120), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    invalidated_reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    updated_at: Mapped[datetime] = updated_at()


class ApprovalDecision(Base):
    """Immutable (trigger) decision record. One approve per approver per request."""

    __tablename__ = tenant_table("approval_decisions")
    __table_args__ = (
        Index("uq_approval_decisions_one_approve", "request_id", "approver_id", unique=True,
              postgresql_where=text("decision = 'approve'")),
    )
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    request_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("approval_requests.id", ondelete="CASCADE"), index=True)
    invoice_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("invoices.id", ondelete="CASCADE"))
    invoice_version: Mapped[int] = mapped_column(Integer)
    content_hash: Mapped[str] = mapped_column(String(64))
    approver_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    approver_roles: Mapped[list[str]] = mapped_column(ARRAY(String(40)))
    decision: Mapped[str] = mapped_column(String(24))  # approve | reject | request_changes | hold | release_hold | comment
    reason_code: Mapped[str | None] = mapped_column(String(60))
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = created_at()
