"""Work queues: exceptions, duplicate review, approvals inbox and decisions, simulated payments."""

from __future__ import annotations

import uuid

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from ..errors import NotFound
from ..models import (
    ApprovalDecision, ApprovalRequest, DuplicateCandidate, ExceptionEvent, FinanceSubmission, Invoice,
    InvoiceException, PaymentInstruction, SimulatedLedgerEntry, User,
)
from ..services import approvals, duplicates, payments, processing, workflow
from ..services import exceptions as exc_svc
from ..services.invoices import get_invoice
from ..services.payments import SIMULATION_NOTICE, FinanceSimConfig
from .common import Dep, Page, PageDep, page, requires, row

router = APIRouter(prefix="/api", tags=["work queues"])


# --- exceptions ---------------------------------------------------------------------------------------------------

@router.get("/exceptions")
async def list_exceptions(status: str = "open,reopened,info_requested,draft", category: str | None = None,
                          severity: str | None = None, invoice_id: uuid.UUID | None = None, p: Page = PageDep,
                          dep: Dep = requires("exception.read")):
    s, ctx = dep
    cond = [InvoiceException.org_id == ctx.org_id, InvoiceException.status.in_(status.split(","))]
    if category:
        cond.append(InvoiceException.category.in_(category.split(",")))
    if severity:
        cond.append(InvoiceException.severity.in_(severity.split(",")))
    if invoice_id:
        cond.append(InvoiceException.invoice_id == invoice_id)
    total = (await s.execute(select(func.count()).select_from(InvoiceException).where(*cond))).scalar_one()
    rows = (await s.execute(select(InvoiceException, Invoice.reference, Invoice.supplier_name, Invoice.currency,
                                   Invoice.grand_total, Invoice.state).join(Invoice, Invoice.id == InvoiceException.invoice_id)
                            .where(*cond).order_by(InvoiceException.created_at.desc()).limit(p.limit).offset(p.offset))).all()
    return page([row(e, extra={"invoice_reference": ref, "supplier_name": sup, "currency": cur, "grand_total": tot,
                               "invoice_state": st}) for e, ref, sup, cur, tot, st in rows], total, p)


@router.get("/exceptions/categories")
async def categories(dep: Dep = requires("exception.read")):
    return [{"key": k, "severity": v[0], "title": v[1], "next_step": v[2]} for k, v in exc_svc.CATEGORIES.items()]


@router.get("/exceptions/{exception_id}")
async def get_exception(exception_id: uuid.UUID, dep: Dep = requires("exception.read")):
    s, ctx = dep
    e = (await s.execute(select(InvoiceException).where(InvoiceException.id == exception_id,
                                                        InvoiceException.org_id == ctx.org_id))).scalar_one_or_none()
    if not e:
        raise NotFound("exception not found")
    evs = (await s.execute(select(ExceptionEvent).where(ExceptionEvent.exception_id == e.id)
                           .order_by(ExceptionEvent.created_at))).scalars().all()
    inv = await s.get(Invoice, e.invoice_id)
    return row(e, extra={"evidence": [row(x) for x in e.evidence], "events": [row(x) for x in evs],
                         "invoice": {"id": inv.id, "reference": inv.reference, "state": inv.state,
                                     "supplier_name": inv.supplier_name}})


class ExceptionAction(BaseModel):
    action: str = Field(pattern=r"^(note|request_info|resolve|reopen|confirm_draft|discard_draft)$")
    note: str = Field(min_length=3, max_length=4000)
    recheck: bool = True


@router.post("/exceptions/{exception_id}/actions")
async def exception_action(exception_id: uuid.UUID, body: ExceptionAction, dep: Dep = requires("exception.manage")):
    """Humans work exceptions. Resolving the last blocking exception re-runs the deterministic checks (it does not
    skip them); confirming an agent draft on an invoice awaiting approval moves it back to exception hold."""
    s, ctx = dep
    e = await exc_svc.act(s, ctx.org_id, exception_id, body.action, body.note, ctx.user.id)
    inv = await get_invoice(s, ctx.org_id, e.invoice_id, lock=True)
    if body.action == "confirm_draft" and inv.state == "pending_approval":
        await approvals.invalidate(s, inv, "blocking exception confirmed", str(ctx.user.id), "user")
        await workflow.transition(s, inv, "exception_hold", trigger="exception_confirmed", actor_id=str(ctx.user.id),
                                  actor_type="user", reason=e.title)
    if body.action == "resolve" and body.recheck and inv.state == "exception_hold" \
            and not await exc_svc.open_blocking(s, inv.id):
        await processing.recheck(s, inv, actor_id=str(ctx.user.id), actor_type="user",
                                 reason=f"blocking exceptions resolved ({e.category})")
    return row(e, extra={"invoice_state": inv.state})


# --- duplicates ---------------------------------------------------------------------------------------------------

@router.get("/duplicates")
async def duplicate_queue(status: str = "open", p: Page = PageDep, dep: Dep = requires("invoice.read")):
    s, ctx = dep
    cond = [DuplicateCandidate.org_id == ctx.org_id, DuplicateCandidate.review_status.in_(status.split(","))]
    total = (await s.execute(select(func.count()).select_from(DuplicateCandidate).where(*cond))).scalar_one()
    cands = (await s.execute(select(DuplicateCandidate).where(*cond).order_by(DuplicateCandidate.score.desc())
                             .limit(p.limit).offset(p.offset))).scalars().all()
    ids = {c.invoice_id for c in cands} | {c.candidate_invoice_id for c in cands}
    invs = {i.id: i for i in (await s.execute(select(Invoice).where(Invoice.id.in_(ids)))).scalars()} if ids else {}

    def brief(i: Invoice | None) -> dict | None:
        return None if not i else {"id": str(i.id), "reference": i.reference, "supplier_name": i.supplier_name,
                                   "invoice_number": i.invoice_number, "invoice_date": i.invoice_date and str(i.invoice_date),
                                   "currency": i.currency, "grand_total": i.grand_total and format(i.grand_total, "f"),
                                   "state": i.state, "received_at": i.received_at.isoformat()}
    return page([row(c, extra={"invoice": brief(invs.get(c.invoice_id)),
                               "candidate": brief(invs.get(c.candidate_invoice_id))}) for c in cands], total, p)


class DuplicateReview(BaseModel):
    decision: str = Field(pattern=r"^(confirm|dismiss)$")
    note: str = Field(min_length=3, max_length=2000)


@router.post("/duplicates/{candidate_id}/review")
async def review_duplicate(candidate_id: uuid.UUID, body: DuplicateReview, dep: Dep = requires("duplicate.review")):
    """The duplicate decision is always human. Dismissing re-runs checks; confirming cancels the newer invoice."""
    s, ctx = dep
    c = await duplicates.review(s, ctx.org_id, candidate_id, body.decision, body.note, ctx.user.id)
    inv = await get_invoice(s, ctx.org_id, c.invoice_id, lock=True)
    if body.decision == "dismiss" and inv.state == "exception_hold" and not await exc_svc.open_blocking(s, inv.id):
        await processing.recheck(s, inv, actor_id=str(ctx.user.id), actor_type="user",
                                 reason="potential duplicate dismissed")
    return row(c, extra={"invoice_state": inv.state})


# --- approvals ----------------------------------------------------------------------------------------------------

async def _decorate(s, ctx, r: ApprovalRequest, inv: Invoice, decisions: bool = False) -> dict:
    """Request + invoice summary + whether *this* user may decide, with the reasons if not. Display only: the service
    re-checks every rule (including currency-aware limits) when a decision is submitted."""
    decs = (await s.execute(select(ApprovalDecision).where(ApprovalDecision.request_id == r.id)
                            .order_by(ApprovalDecision.created_at))).scalars().all()
    approved_by = {str(d.approver_id) for d in decs if d.decision == "approve"}
    uid = str(ctx.user.id)
    blockers = []
    if r.status not in ("pending", "on_hold"):
        blockers.append(f"request is {r.status}")
    if inv.uploaded_by and str(inv.uploaded_by) == uid:
        blockers.append("you uploaded this invoice")
    if r.requested_by_type == "user" and r.requested_by_id == uid:
        blockers.append("you requested this approval")
    if uid in approved_by:
        blockers.append("you already approved")
    if not set(ctx.membership.roles) & set(r.approver_roles):
        blockers.append("your role is not an approver role for this policy")
    lim = ctx.membership.approval_limit
    if lim is not None and r.amount > lim:
        blockers.append(f"amount exceeds your approval limit {format(lim, 'f')}")
    extra = {"invoice": {"id": inv.id, "reference": inv.reference, "supplier_name": inv.supplier_name,
                         "invoice_number": inv.invoice_number, "state": inv.state, "risk_level": inv.risk_level,
                         "due_date": inv.due_date, "current_version": inv.current_version,
                         "grand_total": inv.grand_total, "currency": inv.currency},
             "approvals_so_far": len(approved_by),
             "can_decide": ctx.can("approval.decide") and not blockers,
             "decision_blockers": blockers if ctx.can("approval.decide") else ["your role cannot decide approvals"]}
    if decisions:
        names = {}
        for d in decs:
            if d.approver_id not in names:
                u = await s.get(User, d.approver_id)
                names[d.approver_id] = u.full_name if u else str(d.approver_id)
        extra["decisions"] = [row(d, extra={"approver_name": names[d.approver_id]}) for d in decs]
    return row(r, extra=extra)


@router.get("/approvals")
async def approval_inbox(status: str = "pending,on_hold", mine: bool = False, p: Page = PageDep,
                         dep: Dep = requires("approval.read")):
    s, ctx = dep
    cond = [ApprovalRequest.org_id == ctx.org_id, ApprovalRequest.status.in_(status.split(","))]
    if mine:
        cond.append(ApprovalRequest.approver_roles.overlap(list(ctx.membership.roles)))
    total = (await s.execute(select(func.count()).select_from(ApprovalRequest).where(*cond))).scalar_one()
    rows = (await s.execute(select(ApprovalRequest, Invoice).join(Invoice, Invoice.id == ApprovalRequest.invoice_id)
                            .where(*cond).order_by(ApprovalRequest.expires_at).limit(p.limit).offset(p.offset))).all()
    out = [await _decorate(s, ctx, r, inv) for r, inv in rows]
    return page(out, total, p)


@router.get("/approvals/{request_id}")
async def get_approval(request_id: uuid.UUID, dep: Dep = requires("approval.read")):
    s, ctx = dep
    r = (await s.execute(select(ApprovalRequest).where(ApprovalRequest.id == request_id,
                                                       ApprovalRequest.org_id == ctx.org_id))).scalar_one_or_none()
    if not r:
        raise NotFound("approval request not found")
    inv = await s.get(Invoice, r.invoice_id)
    return await _decorate(s, ctx, r, inv, decisions=True)


class DecisionIn(BaseModel):
    decision: str = Field(pattern=r"^(approve|reject|request_changes|hold|release_hold|comment)$")
    comment: str = Field(default="", max_length=4000)
    reason_code: str | None = Field(default=None, max_length=60)


@router.post("/approvals/{request_id}/decisions")
async def decide(request_id: uuid.UUID, body: DecisionIn, dep: Dep = requires("approval.read")):
    """Separation of duties, approver role, approval limit and stale-version checks are enforced in the service."""
    s, ctx = dep
    r = await approvals.decide(s, principal=ctx.principal, membership=ctx.membership, request_id=request_id,
                               decision=body.decision, comment=body.comment, reason_code=body.reason_code,
                               settings=ctx.org.settings)
    await s.flush()
    await s.refresh(r)
    return row(r)


@router.get("/approvals-meta/reason-codes")
async def reason_codes(dep: Dep = requires("approval.read")):
    return sorted(approvals.REASON_CODES)


# --- simulated payments -------------------------------------------------------------------------------------------

@router.get("/payments")
async def list_payments(status: str | None = None, p: Page = PageDep, dep: Dep = requires("payment.read")):
    s, ctx = dep
    cond = [PaymentInstruction.org_id == ctx.org_id]
    if status:
        cond.append(PaymentInstruction.status.in_(status.split(",")))
    total = (await s.execute(select(func.count()).select_from(PaymentInstruction).where(*cond))).scalar_one()
    rows = (await s.execute(select(PaymentInstruction, Invoice.reference, Invoice.supplier_name)
                            .join(Invoice, Invoice.id == PaymentInstruction.invoice_id).where(*cond)
                            .order_by(PaymentInstruction.created_at.desc()).limit(p.limit).offset(p.offset))).all()
    return {**page([row(pi, extra={"invoice_reference": ref, "supplier_name": sup}) for pi, ref, sup in rows], total, p),
            "notice": SIMULATION_NOTICE}


@router.get("/payments/{instruction_id}")
async def get_payment(instruction_id: uuid.UUID, dep: Dep = requires("payment.read")):
    s, ctx = dep
    pi = (await s.execute(select(PaymentInstruction).where(PaymentInstruction.id == instruction_id,
                                                           PaymentInstruction.org_id == ctx.org_id))).scalar_one_or_none()
    if not pi:
        raise NotFound("payment instruction not found")
    subs = (await s.execute(select(FinanceSubmission).where(FinanceSubmission.instruction_id == pi.id)
                            .order_by(FinanceSubmission.created_at))).scalars().all()
    inv = await s.get(Invoice, pi.invoice_id)
    return row(pi, extra={"submissions": [row(x) for x in subs], "invoice_reference": inv.reference,
                          "notice": SIMULATION_NOTICE})


@router.post("/payments/{instruction_id}/retry")
async def retry_payment(instruction_id: uuid.UUID, dep: Dep = requires("payment.retry")):
    s, ctx = dep
    await payments.retry_submission(s, ctx.org_id, instruction_id, ctx.user.id)
    return {"ok": True, "notice": SIMULATION_NOTICE}


@router.get("/finance-simulator/ledger")
async def sim_ledger(p: Page = PageDep, dep: Dep = requires("payment.read")):
    s, ctx = dep
    total = (await s.execute(select(func.count()).select_from(SimulatedLedgerEntry)
                             .where(SimulatedLedgerEntry.org_id == ctx.org_id))).scalar_one()
    rows = (await s.execute(select(SimulatedLedgerEntry).where(SimulatedLedgerEntry.org_id == ctx.org_id)
                            .order_by(SimulatedLedgerEntry.created_at.desc()).limit(p.limit).offset(p.offset))).scalars()
    return {**page([row(x) for x in rows], total, p), "notice": SIMULATION_NOTICE}


@router.get("/finance-simulator/config")
async def sim_config(dep: Dep = requires("payment.read")):
    s, ctx = dep
    return {"config": FinanceSimConfig.model_validate((ctx.org.settings or {}).get("finance_simulator") or {}).model_dump(),
            "notice": SIMULATION_NOTICE}


@router.put("/finance-simulator/config")
async def put_sim_config(body: FinanceSimConfig, dep: Dep = requires("settings.manage")):
    s, ctx = dep
    ctx.org.settings = {**(ctx.org.settings or {}), "finance_simulator": body.model_dump()}
    from ..adapters.audit import audit

    await audit(s, "finance_simulator.configured", "organization", ctx.org.id, details=body.model_dump())
    return {"config": body.model_dump(), "notice": SIMULATION_NOTICE}

