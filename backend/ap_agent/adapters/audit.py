"""Durable integration_core AuditSink: append-only, hash-chained `audit_events` rows (immutability trigger)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from integration_core import get_correlation_id
from integration_core.context import get_tenant_context
from integration_core.observability import AuditEvent
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import AuditEventRow

GENESIS = "0" * 64


def _digest(row: dict[str, Any]) -> str:
    return hashlib.sha256(json.dumps(row, sort_keys=True, default=str).encode()).hexdigest()


class DbAuditSink:
    """Implements `integration_core.observability.AuditSink`. Writes inside the caller's transaction, so the audit
    record commits or rolls back together with the business change it describes."""

    def __init__(self, session: AsyncSession):
        self.session = session

    async def emit(self, event: AuditEvent, *, invoice_id: uuid.UUID | None = None) -> None:
        # Serialize chain appends per tenant.
        await self.session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"audit:{event.tenant_id}"})
        prev = (await self.session.execute(
            select(AuditEventRow.hash).where(AuditEventRow.org_id == uuid.UUID(event.tenant_id))
            .order_by(AuditEventRow.seq.desc()).limit(1))).scalar_one_or_none() or GENESIS
        body = {
            "org_id": event.tenant_id, "actor_id": event.actor_id, "actor_type": event.actor_type,
            "action": event.action, "resource_type": event.resource_type, "resource_id": event.resource_id,
            "invoice_id": str(invoice_id) if invoice_id else None, "correlation_id": event.correlation_id,
            "outcome": event.outcome, "details": event.details, "occurred_at": event.occurred_at.isoformat(),
            "prev_hash": prev,
        }
        self.session.add(AuditEventRow(
            org_id=uuid.UUID(event.tenant_id), actor_id=event.actor_id, actor_type=event.actor_type,
            action=event.action, resource_type=event.resource_type, resource_id=event.resource_id,
            invoice_id=invoice_id, correlation_id=event.correlation_id, outcome=event.outcome,
            details=json.loads(json.dumps(event.details, default=str)), prev_hash=prev, hash=_digest(body),
            occurred_at=event.occurred_at))
        await self.session.flush()


async def audit(session: AsyncSession, action: str, resource_type: str, resource_id: Any, *,
                details: dict | None = None, invoice_id: uuid.UUID | None = None, outcome: str = "success",
                org_id: uuid.UUID | str | None = None, actor_id: str | None = None, actor_type: str | None = None) -> None:
    """Record an audit event for the current tenant context (bound by integration_core.tenant_scope)."""
    ctx = get_tenant_context()
    tenant = str(org_id or (ctx.tenant_id if ctx else ""))
    if not tenant:
        raise RuntimeError("audit() requires a tenant context")
    event = AuditEvent(tenant_id=tenant, actor_id=actor_id or (ctx.actor_id if ctx and ctx.actor_id else "system"),
                       actor_type=actor_type or (ctx.actor_type if ctx else "system"), action=action,
                       resource_type=resource_type, resource_id=str(resource_id),
                       correlation_id=get_correlation_id(), outcome=outcome, details=details or {},
                       occurred_at=datetime.now(UTC))
    await DbAuditSink(session).emit(event, invoice_id=invoice_id)


async def verify_chain(session: AsyncSession, org_id: uuid.UUID) -> dict:
    rows = (await session.execute(select(AuditEventRow).where(AuditEventRow.org_id == org_id)
                                  .order_by(AuditEventRow.seq))).scalars().all()
    prev = GENESIS
    for r in rows:
        body = {"org_id": str(r.org_id), "actor_id": r.actor_id, "actor_type": r.actor_type, "action": r.action,
                "resource_type": r.resource_type, "resource_id": r.resource_id,
                "invoice_id": str(r.invoice_id) if r.invoice_id else None, "correlation_id": r.correlation_id,
                "outcome": r.outcome, "details": r.details, "occurred_at": r.occurred_at.isoformat(),
                "prev_hash": r.prev_hash}
        if r.prev_hash != prev or _digest(body) != r.hash:
            return {"valid": False, "checked": len(rows), "broken_at_seq": r.seq}
        prev = r.hash
    return {"valid": True, "checked": len(rows)}
