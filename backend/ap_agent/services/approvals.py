"""Human approval: policy selection, approval requests, decisions with separation of duties, multi-approver policies,
expiry and invalidation on change. Every rule here is enforced on the backend; the UI only reflects it.

Separation of duties (enforced in `decide`):
* only an authenticated human principal (kind=user, no service role) may decide — agents, connectors, workers and the
  MCP server cannot;
* the requester and the uploader of the invoice cannot approve it;
* the same person cannot count twice towards a multi-approver policy (also a partial unique index);
* the approver must hold one of the policy's approver roles and, if set, an approval limit covering the amount;
* administrators get no bypass: org_admin does not carry `approval.decide`.
A decision is only valid for the exact invoice version and content hash it was requested for.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal

from integration_core import AccessDenied, Principal
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..errors import Forbidden, InvalidInput, NotFound, PolicyViolation
from ..models import ApprovalDecision, ApprovalPolicy, ApprovalRequest, Invoice, Membership, PaymentInstruction
from ..security import rbac
from . import exceptions as exc_svc
from . import queue, workflow
from .policy import merged

OPEN = ("pending", "on_hold")
REASON_CODES = {"price_dispute", "quantity_dispute", "not_received", "duplicate", "supplier_issue", "policy_breach",
                "insufficient_evidence", "other"}
DEFAULT_POLICY = {"name": "Default (built-in)", "required_approvals": 1, "approver_roles": ["finance_approver"],
                  "expiry_hours": 72, "conditions": {}}


def _matches(cond: dict, inv: Invoice) -> bool:
    amt = inv.grand_total or Decimal(0)
    if "min_amount" in cond and amt < Decimal(str(cond["min_amount"])):
        return False
    if "max_amount" in cond and amt > Decimal(str(cond["max_amount"])):
        return False
    if cond.get("currencies") and inv.currency not in cond["currencies"]:
        return False
    if cond.get("risk_levels") and inv.risk_level not in cond["risk_levels"]:
        return False
    if cond.get("supplier_ids") and str(inv.supplier_id) not in cond["supplier_ids"]:
        return False
    if "has_po" in cond and bool(inv.po_id) != bool(cond["has_po"]):
        return False
    return True


async def select_policy(session: AsyncSession, inv: Invoice) -> tuple[ApprovalPolicy | None, dict]:
    policies = (await session.execute(select(ApprovalPolicy).where(
        ApprovalPolicy.org_id == inv.org_id, ApprovalPolicy.is_active.is_(True))
        .order_by(ApprovalPolicy.priority, ApprovalPolicy.created_at))).scalars().all()
    for p in policies:
        if _matches(p.conditions or {}, inv):
            snap = {"policy_id": str(p.id), "name": p.name, "version": p.version, "conditions": p.conditions,
                    "required_approvals": p.required_approvals, "approver_roles": list(p.approver_roles),
                    "expiry_hours": p.expiry_hours}
            return p, snap
    return None, dict(DEFAULT_POLICY, policy_id=None, version=0)


async def current_request(session: AsyncSession, invoice_id: uuid.UUID) -> ApprovalRequest | None:
    return (await session.execute(select(ApprovalRequest).where(ApprovalRequest.invoice_id == invoice_id)
                                  .order_by(ApprovalRequest.created_at.desc()).limit(1))).scalar_one_or_none()


def risk_summary(inv: Invoice, blocking: list, settings: dict) -> dict:
    return {"risk_level": inv.risk_level, "risk_flags": inv.risk_flags, "duplicate_status": inv.duplicate_status,
            "match_status": inv.match_status, "extraction_confidence": inv.extraction_confidence,
            "open_blocking_exceptions": len(blocking),
            "high_value": bool(inv.grand_total and inv.grand_total >= Decimal(merged(settings)["risk"]["high_value_amount"]))}


async def request_approval(session: AsyncSession, inv: Invoice, settings: dict, *, actor_id: str, actor_type: str,
                           note: str = "", idempotency_key: str | None = None) -> ApprovalRequest:
    """Create (or return the existing) approval request for the invoice's current version. Never approves."""
    if idempotency_key:
        prior = (await session.execute(select(ApprovalRequest).where(
            ApprovalRequest.idempotency_key == idempotency_key))).scalar_one_or_none()
        if prior:
            if prior.invoice_id != inv.id:
                raise PolicyViolation("idempotency key already used for another invoice")
            return prior
    existing = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.invoice_id == inv.id, ApprovalRequest.status.in_(OPEN)))).scalar_one_or_none()
    if existing:
        if existing.invoice_version == inv.current_version and existing.content_hash == inv.content_hash:
            return existing
        await invalidate(session, inv, "invoice changed while approval was open", actor_id, actor_type)
    if inv.state not in ("matched", "approval_expired"):
        raise PolicyViolation(f"approval can only be requested for a matched invoice (state is {inv.state})")
    blocking = await exc_svc.open_blocking(session, inv.id)
    if blocking:
        raise PolicyViolation(f"{len(blocking)} blocking exception(s) must be resolved before approval",
                              details={"exceptions": [str(e.id) for e in blocking]})
    if not inv.grand_total or inv.grand_total <= 0 or not inv.currency:
        raise PolicyViolation("invoice has no payable amount")
    policy, snap = await select_policy(session, inv)
    required = int(snap["required_approvals"])
    rs = risk_summary(inv, blocking, settings)
    if inv.risk_level == "high" and required < 2:
        required, snap["risk_escalation"] = 2, "risk_level high → at least two approvers"
    now = datetime.now(UTC)
    req = ApprovalRequest(org_id=inv.org_id, invoice_id=inv.id, invoice_version=inv.current_version,
                          content_hash=inv.content_hash, amount=inv.grand_total, currency=inv.currency,
                          policy_id=policy.id if policy else None, policy_snapshot=snap, required_approvals=required,
                          approver_roles=list(snap["approver_roles"]), status="pending", requested_by_id=actor_id,
                          requested_by_type=actor_type, request_note=note[:4000], risk_summary=rs,
                          idempotency_key=idempotency_key,
                          expires_at=now + timedelta(hours=int(snap["expiry_hours"])))
    session.add(req)
    await session.flush()
    await workflow.transition(session, inv, "pending_approval", trigger="approval_requested", actor_id=actor_id,
                              actor_type=actor_type, reason=note or f"policy {snap['name']}",
                              deadline=req.expires_at, expected_from={"matched", "approval_expired"})
    await audit(session, "approval.requested", "approval_request", req.id, invoice_id=inv.id, actor_id=actor_id,
                actor_type=actor_type, details={"policy": snap["name"], "required_approvals": required,
                                                "approver_roles": req.approver_roles, "amount": str(req.amount),
                                                "currency": req.currency, "version": req.invoice_version})
    return req


async def invalidate(session: AsyncSession, inv: Invoice, reason: str, actor_id: str, actor_type: str) -> int:
    """Invalidate open or approved-but-unpaid approvals after the document or a material field changed."""
    reqs = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.invoice_id == inv.id,
        ApprovalRequest.status.in_(["pending", "on_hold", "approved"])))).scalars().all()
    n = 0
    for r in reqs:
        if r.status == "approved":
            paid = (await session.execute(select(PaymentInstruction.id).where(
                PaymentInstruction.approval_request_id == r.id))).scalar_one_or_none()
            if paid:
                raise PolicyViolation("a payment instruction already exists for this approval; the invoice can no "
                                      "longer be changed")
        r.status, r.invalidated_reason, r.decided_at = "invalidated", reason[:1000], datetime.now(UTC)
        n += 1
        await audit(session, "approval.invalidated", "approval_request", r.id, invoice_id=inv.id, actor_id=actor_id,
                    actor_type=actor_type, details={"reason": reason[:300], "request_version": r.invoice_version,
                                                    "invoice_version": inv.current_version})
    return n


async def decide(session: AsyncSession, *, principal: Principal, membership: Membership, request_id: uuid.UUID,
                 decision: str, comment: str, reason_code: str | None, settings: dict) -> ApprovalRequest:
    try:
        rbac.check(principal, "approval.decide", "approval_request", str(request_id))
    except AccessDenied as e:
        raise Forbidden(str(e)) from e
    req = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.id == request_id, ApprovalRequest.org_id == uuid.UUID(principal.tenant_id))
        .with_for_update())).scalar_one_or_none()
    if not req:
        raise NotFound("approval request not found")
    inv = (await session.execute(select(Invoice).where(Invoice.id == req.invoice_id).with_for_update(key_share=True))).scalar_one()
    user_id = uuid.UUID(principal.id)
    if decision not in ("approve", "reject", "request_changes", "hold", "release_hold", "comment"):
        raise InvalidInput("unknown decision")
    if decision in ("reject", "request_changes", "hold") and not comment.strip():
        raise InvalidInput("a comment is required for this decision")
    if decision == "reject" and reason_code not in REASON_CODES:
        raise InvalidInput(f"a reason code is required: {sorted(REASON_CODES)}")
    if decision == "release_hold":
        if req.status != "on_hold":
            raise PolicyViolation("request is not on hold")
    elif decision != "comment" and req.status != "pending":
        raise PolicyViolation(f"approval request is {req.status}")
    if req.expires_at <= datetime.now(UTC) and decision in ("approve", "release_hold"):
        raise PolicyViolation("approval request has expired; re-request approval")

    # stale approval protection
    if inv.current_version != req.invoice_version or inv.content_hash != req.content_hash:
        await invalidate(session, inv, "invoice changed after approval was requested", str(user_id), "user")
        raise PolicyViolation("the invoice changed after approval was requested; the request was invalidated")

    if decision == "approve":
        if inv.uploaded_by and inv.uploaded_by == user_id:
            raise Forbidden("separation of duties: the uploader of an invoice cannot approve it")
        if req.requested_by_type == "user" and req.requested_by_id == str(user_id):
            raise Forbidden("separation of duties: the requester cannot approve their own request")
        if not set(membership.roles) & set(req.approver_roles):
            raise Forbidden(f"approver must hold one of {req.approver_roles}")
        if membership.approval_limit is not None:
            if membership.approval_limit_currency and membership.approval_limit_currency != req.currency:
                raise Forbidden(f"approval limit is defined in {membership.approval_limit_currency}; no FX conversion "
                                f"is performed for {req.currency}")
            if req.amount > membership.approval_limit:
                raise Forbidden(f"amount {req.amount} exceeds your approval limit {membership.approval_limit}")
        dup = (await session.execute(select(ApprovalDecision.id).where(
            ApprovalDecision.request_id == req.id, ApprovalDecision.approver_id == user_id,
            ApprovalDecision.decision == "approve"))).scalar_one_or_none()
        if dup:
            raise PolicyViolation("you have already approved this request")
        if await exc_svc.open_blocking(session, inv.id):
            raise PolicyViolation("blocking exceptions are open on this invoice")

    session.add(ApprovalDecision(org_id=req.org_id, request_id=req.id, invoice_id=inv.id,
                                 invoice_version=req.invoice_version, content_hash=req.content_hash,
                                 approver_id=user_id, approver_roles=list(membership.roles), decision=decision,
                                 reason_code=reason_code, comment=comment[:4000]))
    await session.flush()
    await audit(session, f"approval.{decision}", "approval_request", req.id, invoice_id=inv.id,
                details={"reason_code": reason_code, "version": req.invoice_version, "amount": str(req.amount)})
    actor = str(user_id)
    now = datetime.now(UTC)
    if decision == "approve":
        count = (await session.execute(select(func.count(func.distinct(ApprovalDecision.approver_id))).where(
            ApprovalDecision.request_id == req.id, ApprovalDecision.decision == "approve"))).scalar_one()
        if count >= req.required_approvals:
            req.status, req.decided_at = "approved", now
            await workflow.transition(session, inv, "approved", trigger="approval_granted", actor_id=actor,
                                      actor_type="user", reason=f"{count}/{req.required_approvals} approvals",
                                      expected_from={"pending_approval"})
            await queue.enqueue(session, inv.org_id, "prepare_payment", {"invoice_id": str(inv.id)},
                                dedupe_key=f"prepare_payment:{inv.id}")
    elif decision == "reject":
        req.status, req.decided_at = "rejected", now
        await workflow.transition(session, inv, "rejected", trigger="approval_rejected", actor_id=actor,
                                  actor_type="user", reason=f"{reason_code}: {comment}", expected_from={"pending_approval"})
    elif decision == "request_changes":
        req.status, req.decided_at = "changes_requested", now
        await exc_svc.raise_finding(session, inv, exc_svc.Finding(
            category="manual_verification_required", dedupe_key=f"approval:{req.id}",
            description=f"Approver requested changes: {comment}",
            deterministic_result={"approval_request_id": str(req.id)}), "approval", actor, "user")
        await workflow.transition(session, inv, "exception_hold", trigger="approval_changes_requested", actor_id=actor,
                                  actor_type="user", reason=comment, expected_from={"pending_approval"})
    elif decision == "hold":
        req.status = "on_hold"
    elif decision == "release_hold":
        req.status = "pending"
    return req


async def expire_due(session: AsyncSession) -> int:
    """Sweeper: expire pending approvals past their deadline (system actor; never approves or rejects)."""
    due = (await session.execute(select(ApprovalRequest).where(
        ApprovalRequest.status.in_(OPEN), ApprovalRequest.expires_at < datetime.now(UTC))
        .with_for_update(skip_locked=True).limit(100))).scalars().all()
    for r in due:
        r.status, r.decided_at = "expired", datetime.now(UTC)
        inv = await session.get(Invoice, r.invoice_id)
        if inv.state == "pending_approval":
            await workflow.transition(session, inv, "approval_expired", trigger="approval_timeout",
                                      actor_id="sweeper", actor_type="worker", reason="approval deadline passed")
        await audit(session, "approval.expired", "approval_request", r.id, invoice_id=r.invoice_id,
                    org_id=r.org_id, actor_id="sweeper", actor_type="worker", details={})
    return len(due)
