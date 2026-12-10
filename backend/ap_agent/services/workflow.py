"""Authoritative invoice workflow state machine.

Only `transition()` changes `workflow_instances.state` / `invoices.state`. It checks the transition table, applies
optimistic concurrency (lock_version), appends an immutable workflow_events row and an audit event, all in the
caller's transaction. Neither the frontend, nor the AI agent, nor MCP tools can set states directly.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from integration_core import get_correlation_id
from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..errors import InvalidTransition
from ..models import Invoice, PayableKey, WorkflowEvent, WorkflowInstance

S_RECEIVED = "received"
STATES = [
    "received", "scan_pending", "scan_blocked", "extracting", "extraction_failed", "extracted", "validation_failed",
    "validated", "matching", "matched", "exception_hold", "pending_approval", "approved", "rejected",
    "approval_expired", "payment_instruction_prepared", "payment_instruction_submitted", "completed", "failed",
    "cancelled",
]

TRANSITIONS: dict[str, set[str]] = {
    "received": {"scan_pending", "cancelled", "failed"},
    "scan_pending": {"extracting", "scan_blocked", "failed", "cancelled"},
    "scan_blocked": {"scan_pending", "cancelled"},
    "extracting": {"extracted", "extraction_failed", "failed"},
    "extraction_failed": {"extracting", "exception_hold", "cancelled"},
    "extracted": {"validated", "validation_failed", "cancelled"},
    "validation_failed": {"exception_hold", "extracted", "extracting", "cancelled"},
    "validated": {"matching", "cancelled"},
    "matching": {"matched", "exception_hold", "failed"},
    "matched": {"pending_approval", "exception_hold", "extracted", "cancelled"},
    "exception_hold": {"extracted", "extracting", "matching", "pending_approval", "rejected", "cancelled"},
    "pending_approval": {"approved", "rejected", "exception_hold", "approval_expired", "extracted", "cancelled"},
    "approval_expired": {"pending_approval", "exception_hold", "extracted", "cancelled"},
    "approved": {"payment_instruction_prepared", "extracted", "exception_hold"},
    "payment_instruction_prepared": {"payment_instruction_submitted", "exception_hold", "failed"},
    "payment_instruction_submitted": {"completed", "exception_hold"},
    "failed": {"extracting", "scan_pending", "exception_hold", "cancelled"},
    "rejected": set(),
    "completed": set(),
    "cancelled": set(),
}
TERMINAL = {"rejected", "completed", "cancelled"}

# Per-state deadlines (worker recovery & approval expiry are enforced by the sweeper).
STATE_TIMEOUTS = {"scan_pending": timedelta(minutes=10), "extracting": timedelta(minutes=15),
                  "matching": timedelta(minutes=10), "payment_instruction_prepared": timedelta(minutes=30)}
WAITING_ON = {"pending_approval": "human_approval", "exception_hold": "human_review", "scan_blocked": "human_review",
              "extraction_failed": "human_review", "approval_expired": "human_review", "validation_failed": "worker",
              "approved": "worker"}

# States in which extracted values may be corrected (a correction creates a new invoice version).
CORRECTABLE = {"extracted", "validation_failed", "exception_hold", "pending_approval", "approval_expired", "approved",
               "matched", "extraction_failed"}


async def create_instance(session: AsyncSession, invoice: Invoice, actor_id: str, actor_type: str) -> WorkflowInstance:
    wf = WorkflowInstance(org_id=invoice.org_id, invoice_id=invoice.id, state=S_RECEIVED, waiting_on="worker")
    session.add(wf)
    session.add(WorkflowEvent(org_id=invoice.org_id, seq=1, invoice_id=invoice.id, from_state=None, to_state=S_RECEIVED,
                              trigger="intake", reason=f"received via {invoice.channel}", actor_id=actor_id,
                              actor_type=actor_type, correlation_id=get_correlation_id(), evidence_refs=[]))
    await session.flush()
    return wf


async def get_instance(session: AsyncSession, invoice_id: uuid.UUID) -> WorkflowInstance:
    return (await session.execute(select(WorkflowInstance).where(WorkflowInstance.invoice_id == invoice_id))).scalar_one()


def can_transition(from_state: str, to_state: str) -> bool:
    return to_state in TRANSITIONS.get(from_state, set())


async def transition(session: AsyncSession, invoice: Invoice, to_state: str, *, trigger: str, actor_id: str,
                     actor_type: str, reason: str = "", evidence_refs: list[str] | None = None,
                     expected_from: set[str] | None = None, deadline: datetime | None = None) -> WorkflowEvent:
    wf = await get_instance(session, invoice.id)
    if expected_from is not None and wf.state not in expected_from:
        raise InvalidTransition(f"invoice is {wf.state}; expected one of {sorted(expected_from)}",
                                details={"state": wf.state})
    if not can_transition(wf.state, to_state):
        raise InvalidTransition(f"transition {wf.state} → {to_state} is not allowed",
                                details={"from": wf.state, "to": to_state})
    now = datetime.now(UTC)
    if deadline is None and to_state in STATE_TIMEOUTS:
        deadline = now + STATE_TIMEOUTS[to_state]
    res = await session.execute(
        update(WorkflowInstance).where(WorkflowInstance.id == wf.id, WorkflowInstance.lock_version == wf.lock_version)
        .values(state=to_state, lock_version=wf.lock_version + 1, deadline_at=deadline,
                waiting_on=WAITING_ON.get(to_state, "none" if to_state in TERMINAL else "worker"),
                attempts=0 if to_state != wf.state else wf.attempts, updated_at=now)
        .execution_options(synchronize_session=False))
    if res.rowcount != 1:
        raise InvalidTransition("concurrent workflow update; retry", code="concurrent_update")
    seq = (await session.execute(select(func.coalesce(func.max(WorkflowEvent.seq), 0))
                                 .where(WorkflowEvent.invoice_id == invoice.id))).scalar_one() + 1
    ev = WorkflowEvent(org_id=invoice.org_id, seq=seq, invoice_id=invoice.id, from_state=wf.state, to_state=to_state,
                       trigger=trigger, reason=reason[:2000], actor_id=actor_id, actor_type=actor_type,
                       correlation_id=get_correlation_id(), evidence_refs=evidence_refs or [])
    session.add(ev)
    prev = wf.state
    invoice.state = to_state
    if to_state in {"cancelled", "rejected"}:
        # release the business-key claim so a corrected legitimate re-submission is not blocked as a duplicate
        await session.execute(delete(PayableKey).where(PayableKey.invoice_id == invoice.id))
    if to_state in TERMINAL or to_state in {"pending_approval", "exception_hold"}:
        invoice.processed_at = invoice.processed_at or now
    await session.flush()
    await session.refresh(wf)
    await audit(session, "workflow.transition", "invoice", invoice.id, invoice_id=invoice.id,
                details={"from": prev, "to": to_state, "trigger": trigger, "reason": reason[:500],
                         "evidence_refs": (evidence_refs or [])[:20]}, actor_id=actor_id, actor_type=actor_type)
    return ev
