"""SIMULATED payment instructions. NO MONEY IS EVER TRANSFERRED.

* `prepare_instruction` creates a payment *instruction* record only after the required human approvals exist for the
  invoice's current version. Durable idempotency: the instruction's idempotency key is unique in PostgreSQL and the
  invoice can have at most one instruction (unique invoice_id); a DB trigger makes the financial fields immutable and a
  CHECK constraint keeps `simulated` TRUE.
* `submit_instruction` sends it to the *simulated finance system* through a Project 2 TargetConnector
  (`FinanceSimulatorTarget`), using integration_core's retry policy and idempotency keys. The simulator persists to its
  own table, deduplicates by idempotency key, and can be configured to fail (transient or permanent) for demos.
There is no bank, payment rail or money-moving code path anywhere in this application.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any, ClassVar, Literal

from integration_core import TenantContext
from integration_core.connectors import (
    Capability, ConnectorKind, ConnectorRuntime, ConnectorSpec, HealthReport, HealthStatus, TargetConnector,
    TargetRecord, WriteResult,
)
from integration_core.errors import PermanentError, TransientError
from integration_core.sync import RetryPolicy, make_idempotency_key, retry_async
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..adapters.metrics import metrics
from ..errors import NotFound, PolicyViolation
from ..models import (
    ApprovalDecision, ApprovalRequest, FinanceSubmission, Invoice, PaymentInstruction, SimulatedLedgerEntry, Supplier,
)
from . import exceptions as exc_svc
from . import queue, workflow
from .invoices import next_reference
from .suppliers import verify as verify_supplier

SIMULATION_NOTICE = "SIMULATED PAYMENT — NO MONEY TRANSFERRED"
CONNECTOR_ID = "finance-simulator"


class FinanceSimConfig(BaseModel):
    """Behaviour of the simulated finance system (per tenant, in org settings `finance_simulator`)."""

    mode: Literal["normal", "transient_failures", "reject_all"] = "normal"
    transient_failures_per_instruction: int = Field(default=2, ge=0, le=10)


class FinanceSimulatorTarget(TargetConnector):
    """DEMO/SIMULATION ONLY. A Project 2 target connector implementing integration_core's TargetConnector contract over
    the simulator's own PostgreSQL table. It records instructions; it never contacts a bank."""

    spec: ClassVar[ConnectorSpec] = ConnectorSpec(
        type="finance_simulator", display_name="Simulated finance system", kind=ConnectorKind.TARGET,
        config_model=FinanceSimConfig,
        capabilities=frozenset({Capability.WRITE, Capability.UPSERT, Capability.LOOKUP, Capability.IDEMPOTENCY_KEYS}),
        description=f"Records payment instructions in a simulated ledger. {SIMULATION_NOTICE}.", is_demo=True)

    def __init__(self, config: BaseModel | dict[str, Any], runtime: ConnectorRuntime, *, session: AsyncSession,
                 attempt_offset: int = 0):
        super().__init__(config, runtime)
        self.session, self.attempt_offset, self.calls = session, attempt_offset, 0
        self.org_id = uuid.UUID(runtime.tenant.tenant_id)

    async def health_check(self) -> HealthReport:
        return HealthReport(status=HealthStatus.HEALTHY, message=f"simulator ({self.config.mode}); {SIMULATION_NOTICE}")

    async def get(self, entity: str, key: str) -> TargetRecord | None:
        row = (await self.session.execute(select(SimulatedLedgerEntry).where(
            SimulatedLedgerEntry.org_id == self.org_id, SimulatedLedgerEntry.instruction_reference == key)
            .order_by(SimulatedLedgerEntry.created_at.desc()).limit(1))).scalar_one_or_none()
        return TargetRecord(key=key, data=row.payload, updated_at=row.updated_at, version=row.external_ref) if row else None

    async def upsert(self, entity: str, key: str, payload: dict[str, Any], *,
                     idempotency_key: str | None = None) -> WriteResult:
        if entity != "payment_instruction" or not idempotency_key:
            raise PermanentError("simulator accepts only payment_instruction writes with an idempotency key")
        self.calls += 1
        attempt = self.attempt_offset + self.calls
        cfg: FinanceSimConfig = self.config
        if cfg.mode == "reject_all":
            raise PermanentError("simulated finance system rejected the instruction (mode=reject_all)")
        if cfg.mode == "transient_failures" and attempt <= cfg.transient_failures_per_instruction:
            raise TransientError(f"simulated finance system unavailable (attempt {attempt})")
        ext = f"SIM-{uuid.uuid4().hex[:12].upper()}"
        res = await self.session.execute(insert(SimulatedLedgerEntry).values(
            id=uuid.uuid4(), org_id=self.org_id, external_ref=ext, idempotency_key=idempotency_key,
            instruction_reference=key, supplier_code=payload["supplier_code"], beneficiary_ref=payload["beneficiary_ref"],
            currency=payload["currency"], amount=payload["amount"], payload=payload, status="queued_simulated",
            note=SIMULATION_NOTICE).on_conflict_do_nothing(index_elements=["org_id", "idempotency_key"])
            .returning(SimulatedLedgerEntry.external_ref))
        created = res.scalar_one_or_none()
        if created:
            return WriteResult(key=key, operation="created", target_id=created, status_code=201)
        prior = (await self.session.execute(select(SimulatedLedgerEntry.external_ref).where(
            SimulatedLedgerEntry.org_id == self.org_id, SimulatedLedgerEntry.idempotency_key == idempotency_key)))\
            .scalar_one()
        return WriteResult(key=key, operation="unchanged", target_id=prior, status_code=200, replayed=True)


async def _approval_for(session: AsyncSession, inv: Invoice) -> tuple[ApprovalRequest, list[str]]:
    req = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.invoice_id == inv.id, ApprovalRequest.status == "approved")
        .order_by(ApprovalRequest.decided_at.desc()).limit(1))).scalar_one_or_none()
    if not req:
        raise PolicyViolation("no approved approval request: human approval is required before a payment instruction")
    if req.invoice_version != inv.current_version or req.content_hash != inv.content_hash:
        raise PolicyViolation("approval is stale: the invoice changed after it was approved")
    approvers = (await session.execute(select(func.distinct(ApprovalDecision.approver_id)).where(
        ApprovalDecision.request_id == req.id, ApprovalDecision.decision == "approve",
        ApprovalDecision.invoice_version == inv.current_version))).scalars().all()
    if len(approvers) < req.required_approvals:
        raise PolicyViolation(f"approval incomplete: {len(approvers)}/{req.required_approvals}")
    if inv.uploaded_by and inv.uploaded_by in approvers:
        raise PolicyViolation("separation of duties violated: uploader is among the approvers")
    return req, [str(a) for a in approvers]


async def prepare_instruction(session: AsyncSession, inv: Invoice, *, actor_id: str, actor_type: str) -> PaymentInstruction:
    existing = (await session.execute(select(PaymentInstruction).where(
        PaymentInstruction.invoice_id == inv.id))).scalar_one_or_none()
    if existing:
        return existing
    if inv.state != "approved":
        raise PolicyViolation(f"payment instructions require an approved invoice (state is {inv.state})")
    req, approvers = await _approval_for(session, inv)
    if await exc_svc.open_blocking(session, inv.id):
        raise PolicyViolation("blocking exceptions are open")
    supplier = await session.get(Supplier, inv.supplier_id) if inv.supplier_id else None
    if not supplier:
        raise PolicyViolation("no resolved supplier")
    issues = verify_supplier(supplier, inv)
    if issues:
        raise PolicyViolation("supplier is not payable: " + "; ".join(i["message"] for i in issues))
    key = make_idempotency_key(tenant_id=str(inv.org_id), connector_id=CONNECTOR_ID, entity="payment_instruction",
                               external_id=str(inv.id), discriminator=f"v{inv.current_version}:{inv.content_hash}")
    ref = await next_reference(session, inv.org_id, "PAY", PaymentInstruction)
    res = await session.execute(insert(PaymentInstruction).values(
        id=uuid.uuid4(), org_id=inv.org_id, reference=ref, invoice_id=inv.id, invoice_version=inv.current_version,
        content_hash=inv.content_hash, approval_request_id=req.id, approver_ids=approvers, supplier_id=supplier.id,
        beneficiary_ref=supplier.beneficiary_ref, currency=inv.currency, amount=inv.grand_total,
        requested_execution_date=inv.due_date, status="prepared", idempotency_key=key, simulated=True,
        created_by=actor_id).on_conflict_do_nothing().returning(PaymentInstruction.id))
    pid = res.scalar_one_or_none()
    pi = await session.get(PaymentInstruction, pid) if pid else (await session.execute(select(PaymentInstruction).where(
        PaymentInstruction.invoice_id == inv.id))).scalar_one()
    if not pid:
        return pi
    await workflow.transition(session, inv, "payment_instruction_prepared", trigger="payment_instruction_created",
                              actor_id=actor_id, actor_type=actor_type,
                              reason=f"{SIMULATION_NOTICE}. Instruction {ref} for {inv.currency} {inv.grand_total}",
                              evidence_refs=[f"approval:{req.id}"], expected_from={"approved"})
    await audit(session, "payment.instruction_prepared", "payment_instruction", pi.id, invoice_id=inv.id,
                actor_id=actor_id, actor_type=actor_type,
                details={"reference": ref, "amount": str(inv.grand_total), "currency": inv.currency,
                         "approvers": approvers, "simulated": True, "notice": SIMULATION_NOTICE})
    await queue.enqueue(session, inv.org_id, "submit_payment", {"instruction_id": str(pi.id)},
                        dedupe_key=f"submit_payment:{pi.id}")
    return pi


def instruction_payload(pi: PaymentInstruction, supplier: Supplier, inv: Invoice) -> dict:
    return {"instruction_reference": pi.reference, "invoice_reference": inv.reference,
            "supplier_invoice_number": inv.invoice_number, "supplier_code": supplier.code,
            "beneficiary_ref": pi.beneficiary_ref, "currency": pi.currency, "amount": str(pi.amount),
            "requested_execution_date": pi.requested_execution_date.isoformat() if pi.requested_execution_date else None,
            "approvers": pi.approver_ids, "simulated": True, "notice": SIMULATION_NOTICE}


async def submit_instruction(session: AsyncSession, instruction_id: uuid.UUID, settings: dict, *, actor_id: str,
                             actor_type: str = "worker") -> PaymentInstruction:
    pi = (await session.execute(select(PaymentInstruction).where(PaymentInstruction.id == instruction_id)
                                .with_for_update())).scalar_one_or_none()
    if not pi:
        raise NotFound("payment instruction not found")
    if pi.status == "submitted":
        return pi
    inv = (await session.execute(select(Invoice).where(Invoice.id == pi.invoice_id).with_for_update(key_share=True))).scalar_one()
    if inv.state != "payment_instruction_prepared":
        raise PolicyViolation(f"invoice is {inv.state}; expected payment_instruction_prepared")
    if inv.current_version != pi.invoice_version or inv.content_hash != pi.content_hash:
        raise PolicyViolation("invoice changed after the instruction was prepared")
    supplier = await session.get(Supplier, pi.supplier_id)
    cfg = FinanceSimConfig.model_validate(settings.get("finance_simulator") or {})
    runtime = ConnectorRuntime(tenant=TenantContext(tenant_id=str(pi.org_id), actor_id=actor_id, actor_type="system"),
                               connector_id=CONNECTOR_ID, metrics=metrics)
    target = FinanceSimulatorTarget(cfg, runtime, session=session, attempt_offset=pi.attempts)
    payload = instruction_payload(pi, supplier, inv)
    policy = RetryPolicy(max_attempts=3, base_delay=0.2, max_delay=1.0, jitter="none")
    t0 = datetime.now(UTC)
    try:
        result, attempts = await retry_async(
            lambda: target.upsert("payment_instruction", pi.reference, payload, idempotency_key=pi.idempotency_key),
            policy, timeout=15)
    except (TransientError, PermanentError) as e:
        pi.attempts += target.calls
        transient = isinstance(e, TransientError)
        pi.status, pi.last_error = ("submission_failed" if transient else "rejected_by_finance"), str(e)[:1000]
        session.add(FinanceSubmission(org_id=pi.org_id, instruction_id=pi.id, attempt=pi.attempts,
                                      status="transient_error" if transient else "rejected",
                                      error_category="transient" if transient else "permanent",
                                      response={"error": str(e)[:500]},
                                      duration_ms=(datetime.now(UTC) - t0).total_seconds() * 1000))
        await exc_svc.raise_finding(session, inv, exc_svc.Finding(
            category="finance_system_failure", dedupe_key=f"pi:{pi.id}",
            description=f"Submission of {pi.reference} to the simulated finance system failed: {e}. "
                        f"{'Retry when the system recovers.' if transient else 'The finance system rejected it.'}",
            deterministic_result={"attempts": pi.attempts, "transient": transient}, blocking=False), "payments")
        await audit(session, "payment.submission_failed", "payment_instruction", pi.id, invoice_id=inv.id,
                    actor_id=actor_id, actor_type=actor_type, outcome="failure",
                    details={"error": str(e)[:300], "attempts": pi.attempts, "transient": transient})
        metrics.increment("payment_submissions_total", outcome="failed")
        return pi
    pi.attempts += target.calls
    pi.status, pi.external_ref, pi.last_error = "submitted", result.target_id, None
    session.add(FinanceSubmission(org_id=pi.org_id, instruction_id=pi.id, attempt=pi.attempts,
                                  status="replayed" if result.replayed else "acknowledged",
                                  status_code=result.status_code, response=result.model_dump(),
                                  duration_ms=(datetime.now(UTC) - t0).total_seconds() * 1000))
    await exc_svc.reconcile_source(session, inv, "payments", [])
    await workflow.transition(session, inv, "payment_instruction_submitted", trigger="finance_acknowledged",
                              actor_id=actor_id, actor_type=actor_type,
                              reason=f"{SIMULATION_NOTICE}. Simulator ref {result.target_id}",
                              expected_from={"payment_instruction_prepared"})
    await workflow.transition(session, inv, "completed", trigger="simulated_settlement_recorded", actor_id=actor_id,
                              actor_type=actor_type, reason=f"{SIMULATION_NOTICE}. Recorded in the simulated ledger.")
    await audit(session, "payment.instruction_submitted", "payment_instruction", pi.id, invoice_id=inv.id,
                actor_id=actor_id, actor_type=actor_type,
                details={"external_ref": result.target_id, "replayed": result.replayed, "attempts": attempts,
                         "simulated": True, "notice": SIMULATION_NOTICE})
    metrics.increment("payment_submissions_total", outcome="submitted")
    return pi


async def retry_submission(session: AsyncSession, org_id: uuid.UUID, instruction_id: uuid.UUID, user_id: uuid.UUID) -> None:
    pi = await session.get(PaymentInstruction, instruction_id)
    if not pi or pi.org_id != org_id:
        raise NotFound("payment instruction not found")
    if pi.status != "submission_failed":
        raise PolicyViolation(f"instruction is {pi.status}; only failed submissions can be retried")
    await audit(session, "payment.retry_requested", "payment_instruction", pi.id, invoice_id=pi.invoice_id, details={})
    await queue.enqueue(session, org_id, "submit_payment", {"instruction_id": str(pi.id)},
                        dedupe_key=f"submit_payment:{pi.id}")
