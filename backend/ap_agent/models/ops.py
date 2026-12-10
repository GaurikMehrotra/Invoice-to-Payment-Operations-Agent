"""Audit events (hash-chained, append-only), AI invocations, MCP tool calls, operational events, evaluations."""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, Integer, Numeric, String, Text, text
from sqlalchemy.orm import Mapped, mapped_column

from .base import Base, created_at, org_fk, pk, tenant_table


class AuditEventRow(Base):
    __tablename__ = tenant_table("audit_events")
    __table_args__ = (Index("ix_audit_events_resource", "org_id", "resource_type", "resource_id"),
                      Index("ix_audit_events_org_seq", "org_id", "seq"))
    id: Mapped[uuid.UUID] = pk()
    seq: Mapped[int] = mapped_column(BigInteger, server_default=text("nextval('audit_events_seq')"), unique=True)
    org_id: Mapped[uuid.UUID] = org_fk()
    actor_id: Mapped[str] = mapped_column(String(120))
    actor_type: Mapped[str] = mapped_column(String(20))
    action: Mapped[str] = mapped_column(String(80))
    resource_type: Mapped[str] = mapped_column(String(40))
    resource_id: Mapped[str] = mapped_column(String(120))
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    outcome: Mapped[str] = mapped_column(String(20))
    details: Mapped[dict] = mapped_column(default=dict)  # redacted by integration_core before reaching the sink
    prev_hash: Mapped[str] = mapped_column(String(64))
    hash: Mapped[str] = mapped_column(String(64))
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class AIInvocation(Base):
    __tablename__ = tenant_table("ai_invocations")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("invoices.id", ondelete="SET NULL"), index=True)
    agent_run_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("agent_runs.id", ondelete="SET NULL"))
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(20))  # live_model | demo_deterministic
    task: Mapped[str] = mapped_column(String(40))  # extraction | exception_summary | classification | po_suggestion | intent
    status: Mapped[str] = mapped_column(String(20))  # succeeded | failed | rejected_output | blocked_limit
    error_category: Mapped[str | None] = mapped_column(String(40))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[Decimal] = mapped_column(Numeric(12, 6), default=Decimal("0"))
    cost_source: Mapped[str] = mapped_column(String(20), default="estimated")
    duration_ms: Mapped[float] = mapped_column(default=0)
    retries: Mapped[int] = mapped_column(Integer, default=0)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()


class MCPToolCall(Base):
    __tablename__ = tenant_table("mcp_tool_calls")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    tool: Mapped[str] = mapped_column(String(60))
    principal_id: Mapped[str] = mapped_column(String(120))
    principal_kind: Mapped[str] = mapped_column(String(20))
    channel: Mapped[str] = mapped_column(String(20))  # mcp_stdio | mcp_http | agent_graph
    invoice_id: Mapped[uuid.UUID | None] = mapped_column(index=True)
    arguments: Mapped[dict] = mapped_column(default=dict)  # redacted
    result_summary: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20))  # ok | denied | invalid | error | rate_limited | timeout
    error: Mapped[str | None] = mapped_column(Text)
    idempotency_key: Mapped[str | None] = mapped_column(String(120))
    duration_ms: Mapped[float] = mapped_column(default=0)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()


class OperationalEvent(Base):
    __tablename__ = tenant_table("operational_events")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    event_type: Mapped[str] = mapped_column(String(60))
    source: Mapped[str] = mapped_column(String(60))
    severity: Mapped[str] = mapped_column(String(10), default="info")
    message: Mapped[str] = mapped_column(Text)
    detail: Mapped[dict] = mapped_column(default=dict)
    correlation_id: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = created_at()


class EvaluationRun(Base):
    __tablename__ = tenant_table("evaluation_runs")
    id: Mapped[uuid.UUID] = pk()
    org_id: Mapped[uuid.UUID] = org_fk()
    dataset: Mapped[str] = mapped_column(String(80))
    dataset_hash: Mapped[str] = mapped_column(String(64))
    pipeline: Mapped[str] = mapped_column(String(30))  # deterministic_baseline | ai_assisted
    provider: Mapped[str] = mapped_column(String(40))
    model: Mapped[str | None] = mapped_column(String(80))
    mode: Mapped[str] = mapped_column(String(20))
    config: Mapped[dict] = mapped_column(default=dict)
    status: Mapped[str] = mapped_column(String(20))
    metrics: Mapped[dict] = mapped_column(default=dict)
    per_case: Mapped[list] = mapped_column(default=list)
    started_by: Mapped[str] = mapped_column(String(120))
    error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = created_at()
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
