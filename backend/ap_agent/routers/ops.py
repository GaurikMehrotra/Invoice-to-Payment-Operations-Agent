"""AI and agent activity, MCP activity, audit trail, dashboards and offline evaluation.

Dashboards never add amounts across currencies (no FX); every monetary aggregate is grouped by currency.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter
from pydantic import BaseModel, Field
from sqlalchemy import and_, case, func, select

from ..adapters.audit import audit, verify_chain
from ..errors import NotFound
from ..models import (
    AgentRun, AgentStep, AIExplanation, AIInvocation, ApprovalRequest, AuditEventRow, EvaluationRun, Invoice,
    InvoiceException, MCPToolCall, OperationalEvent, PaymentInstruction, Task, WorkflowEvent, WorkflowInstance,
)
from ..services import evaluation
from ..services.agent import investigation
from ..services.agent.tools import DESCRIPTIONS, ToolCaller, json_schemas
from ..services.ai.gateway import provider_status
from ..services.invoices import get_invoice
from .common import Dep, Page, PageDep, page, requires, row

router = APIRouter(prefix="/api", tags=["ai, agent, audit, dashboards"])


def _since(days: int) -> datetime:
    return datetime.now(UTC) - timedelta(days=max(1, min(days, 365)))


# --- AI provider + invocations -------------------------------------------------------------------------------------

@router.get("/ai/status")
async def ai_status(dep: Dep = requires("invoice.read")):
    return provider_status()


@router.get("/ai/invocations")
async def ai_invocations(invoice_id: uuid.UUID | None = None, task: str | None = None, status: str | None = None,
                         p: Page = PageDep, dep: Dep = requires("ai.read")):
    s, ctx = dep
    cond = [AIInvocation.org_id == ctx.org_id]
    if invoice_id:
        cond.append(AIInvocation.invoice_id == invoice_id)
    if task:
        cond.append(AIInvocation.task == task)
    if status:
        cond.append(AIInvocation.status == status)
    total = (await s.execute(select(func.count()).select_from(AIInvocation).where(*cond))).scalar_one()
    rows = (await s.execute(select(AIInvocation).where(*cond).order_by(AIInvocation.created_at.desc())
                            .limit(p.limit).offset(p.offset))).scalars().all()
    return page([row(r) for r in rows], total, p)


# --- agent: investigation + operator assistant ---------------------------------------------------------------------

class InvestigateIn(BaseModel):
    allow_drafts: bool = Field(False, description="Let the agent draft (never open or close) an exception.")


@router.post("/invoices/{invoice_id}/investigate")
async def investigate(invoice_id: uuid.UUID, body: InvestigateIn, dep: Dep = requires("ai.invoke")):
    s, ctx = dep
    await get_invoice(s, ctx.org_id, invoice_id)  # 404 inside the tenant
    # The graph runs in its own transactions; this request transaction holds no locks meanwhile (READ COMMITTED,
    # so the reads below see what the graph committed). Audit afterwards.
    run_id = await investigation.investigate(ctx.org_id, invoice_id, requested_by=str(ctx.user.id),
                                             allow_drafts=body.allow_drafts, correlation_id=ctx.correlation_id)
    await audit(s, "agent.investigation_requested", "invoice", invoice_id, invoice_id=invoice_id,
                details={"allow_drafts": body.allow_drafts, "run_id": str(run_id)})
    return await _run_payload(s, ctx.org_id, run_id)


class AskIn(BaseModel):
    question: str = Field(min_length=2, max_length=2000)
    invoice_id: uuid.UUID | None = None


@router.post("/agent/ask")
async def ask(body: AskIn, dep: Dep = requires("ai.invoke")):
    """Operator assistant. Executes read-only tools only; write tools come back as *proposals* for the human UI."""
    s, ctx = dep
    if body.invoice_id:
        await get_invoice(s, ctx.org_id, body.invoice_id)
    caller = ToolCaller(org_id=ctx.org_id, principal_id=str(ctx.user.id), principal_kind="user",
                        roles=frozenset(ctx.principal.roles), channel="agent_graph",
                        correlation_id=ctx.correlation_id)
    return await investigation.ask(caller, body.question, body.invoice_id)


async def _run_payload(s, org_id: uuid.UUID, run_id: uuid.UUID) -> dict:
    run = (await s.execute(select(AgentRun).where(AgentRun.id == run_id, AgentRun.org_id == org_id))).scalar_one_or_none()
    if not run:
        raise NotFound("agent run not found")
    steps = (await s.execute(select(AgentStep).where(AgentStep.run_id == run_id).order_by(AgentStep.seq))).scalars().all()
    expl = (await s.execute(select(AIExplanation).where(AIExplanation.invoice_id == run.invoice_id,
                                                        AIExplanation.kind == "investigation",
                                                        AIExplanation.created_at >= run.started_at)
                            .order_by(AIExplanation.created_at.desc()).limit(1))).scalar_one_or_none()
    calls = (await s.execute(select(MCPToolCall).where(MCPToolCall.org_id == org_id,
                                                       MCPToolCall.invoice_id == run.invoice_id,
                                                       MCPToolCall.created_at >= run.started_at)
                             .order_by(MCPToolCall.created_at))).scalars().all()
    return {"run": row(run, exclude={"checkpoint"}), "steps": [row(x) for x in steps],
            "explanation": row(expl) if expl else None, "tool_calls": [row(c) for c in calls],
            "notice": "AI output is a draft for a human reviewer. It cannot approve, pay, or close exceptions."}


@router.get("/agent/runs")
async def agent_runs(invoice_id: uuid.UUID | None = None, p: Page = PageDep, dep: Dep = requires("ai.read")):
    s, ctx = dep
    cond = [AgentRun.org_id == ctx.org_id] + ([AgentRun.invoice_id == invoice_id] if invoice_id else [])
    total = (await s.execute(select(func.count()).select_from(AgentRun).where(*cond))).scalar_one()
    rows = (await s.execute(select(AgentRun, Invoice.reference).join(Invoice, Invoice.id == AgentRun.invoice_id)
                            .where(*cond).order_by(AgentRun.started_at.desc()).limit(p.limit).offset(p.offset))).all()
    return page([row(r, exclude={"checkpoint"}, extra={"invoice_reference": ref}) for r, ref in rows], total, p)


@router.get("/agent/runs/{run_id}")
async def agent_run(run_id: uuid.UUID, dep: Dep = requires("ai.read")):
    s, ctx = dep
    return await _run_payload(s, ctx.org_id, run_id)


@router.get("/invoices/{invoice_id}/explanations")
async def explanations(invoice_id: uuid.UUID, dep: Dep = requires("invoice.read")):
    s, ctx = dep
    rows = (await s.execute(select(AIExplanation).where(AIExplanation.org_id == ctx.org_id,
                                                        AIExplanation.invoice_id == invoice_id)
                            .order_by(AIExplanation.created_at.desc()).limit(20))).scalars().all()
    return [row(r) for r in rows]


# --- MCP -----------------------------------------------------------------------------------------------------------

@router.get("/mcp/tools")
async def mcp_tools(dep: Dep = requires("mcp.read")):
    schemas = json_schemas()
    return [{"name": n, "description": DESCRIPTIONS[n], "input_schema": schemas[n],
             "read_only": n in {"get_invoice", "find_purchase_order", "compare_receipt"}} for n in DESCRIPTIONS]


@router.get("/mcp/calls")
async def mcp_calls(tool: str | None = None, status: str | None = None, invoice_id: uuid.UUID | None = None,
                    p: Page = PageDep, dep: Dep = requires("mcp.read")):
    s, ctx = dep
    cond = [MCPToolCall.org_id == ctx.org_id]
    if tool:
        cond.append(MCPToolCall.tool == tool)
    if status:
        cond.append(MCPToolCall.status == status)
    if invoice_id:
        cond.append(MCPToolCall.invoice_id == invoice_id)
    total = (await s.execute(select(func.count()).select_from(MCPToolCall).where(*cond))).scalar_one()
    rows = (await s.execute(select(MCPToolCall).where(*cond).order_by(MCPToolCall.created_at.desc())
                            .limit(p.limit).offset(p.offset))).scalars().all()
    return page([row(r) for r in rows], total, p)


# --- audit ---------------------------------------------------------------------------------------------------------

@router.get("/audit/events")
async def audit_events(action: str | None = None, resource_type: str | None = None, actor_id: str | None = None,
                       invoice_id: uuid.UUID | None = None, p: Page = PageDep, dep: Dep = requires("audit.read")):
    s, ctx = dep
    cond = [AuditEventRow.org_id == ctx.org_id]
    if action:
        cond.append(AuditEventRow.action.like(f"{action}%"))
    if resource_type:
        cond.append(AuditEventRow.resource_type == resource_type)
    if actor_id:
        cond.append(AuditEventRow.actor_id == actor_id)
    if invoice_id:
        cond.append(AuditEventRow.invoice_id == invoice_id)
    total = (await s.execute(select(func.count()).select_from(AuditEventRow).where(*cond))).scalar_one()
    rows = (await s.execute(select(AuditEventRow).where(*cond).order_by(AuditEventRow.seq.desc())
                            .limit(p.limit).offset(p.offset))).scalars().all()
    return page([row(r) for r in rows], total, p)


@router.get("/audit/verify")
async def audit_verify(dep: Dep = requires("audit.read")):
    s, ctx = dep
    return await verify_chain(s, ctx.org_id)


@router.get("/ops/events")
async def ops_events(severity: str | None = None, p: Page = PageDep, dep: Dep = requires("audit.read")):
    s, ctx = dep
    cond = [OperationalEvent.org_id == ctx.org_id] + ([OperationalEvent.severity == severity] if severity else [])
    total = (await s.execute(select(func.count()).select_from(OperationalEvent).where(*cond))).scalar_one()
    rows = (await s.execute(select(OperationalEvent).where(*cond).order_by(OperationalEvent.created_at.desc())
                            .limit(p.limit).offset(p.offset))).scalars().all()
    return page([row(r) for r in rows], total, p)


# --- dashboards ----------------------------------------------------------------------------------------------------

@router.get("/dashboards/operations")
async def dash_operations(days: int = 30, dep: Dep = requires("invoice.read")):
    s, ctx = dep
    org = ctx.org_id
    since = _since(days)
    by_state = dict((await s.execute(select(Invoice.state, func.count()).where(Invoice.org_id == org)
                                     .group_by(Invoice.state))).all())
    by_channel = dict((await s.execute(select(Invoice.channel, func.count()).where(
        Invoice.org_id == org, Invoice.received_at >= since).group_by(Invoice.channel))).all())
    open_exc = [{"category": c, "severity": sev, "count": n} for c, sev, n in (await s.execute(
        select(InvoiceException.category, InvoiceException.severity, func.count()).where(
            InvoiceException.org_id == org, InvoiceException.status.in_(["open", "reopened", "info_requested"]))
        .group_by(InvoiceException.category, InvoiceException.severity).order_by(func.count().desc()))).all()]
    daily = [{"day": d.isoformat(), "received": n} for d, n in (await s.execute(
        select(func.date_trunc("day", Invoice.received_at).label("d"), func.count()).where(
            Invoice.org_id == org, Invoice.received_at >= since).group_by("d").order_by("d"))).all()]
    tasks = dict((await s.execute(select(Task.status, func.count()).where(Task.org_id == org)
                                  .group_by(Task.status))).all())
    now = datetime.now(UTC)
    stuck = (await s.execute(select(func.count()).select_from(WorkflowInstance).where(
        WorkflowInstance.org_id == org, WorkflowInstance.waiting_on == "worker",
        WorkflowInstance.deadline_at < now))).scalar_one()
    overdue_approvals = (await s.execute(select(func.count()).select_from(ApprovalRequest).where(
        ApprovalRequest.org_id == org, ApprovalRequest.status == "pending",
        ApprovalRequest.expires_at < now + timedelta(hours=24)))).scalar_one()
    touchless = (await s.execute(select(func.count()).select_from(Invoice).where(
        Invoice.org_id == org, Invoice.received_at >= since,
        ~select(InvoiceException.id).where(InvoiceException.invoice_id == Invoice.id,
                                           InvoiceException.status != "draft").exists()))).scalar_one()
    recent = sum(by_channel.values())
    return {"window_days": days, "invoices_by_state": by_state, "received_by_channel": by_channel,
            "received_daily": daily, "open_exceptions": open_exc, "task_queue": tasks,
            "stuck_workflows": stuck, "approvals_expiring_24h": overdue_approvals,
            "exception_free_rate_pct": round(100 * touchless / recent, 1) if recent else None}


@router.get("/dashboards/finance")
async def dash_finance(dep: Dep = requires("finance_dashboard.read")):
    """Amounts grouped by currency. No FX conversion is ever applied."""
    s, ctx = dep
    org = ctx.org_id
    buckets = {"awaiting_approval": ["pending_approval"], "approved_not_paid": ["approved", "payment_instruction_prepared",
                                                                               "payment_submitted"],
               "on_hold": ["exception_hold", "validation_failed", "approval_expired"], "completed": ["completed"]}
    out: dict[str, list] = {}
    for name, states in buckets.items():
        out[name] = [{"currency": c, "count": n, "amount": str(a or 0)} for c, n, a in (await s.execute(
            select(Invoice.currency, func.count(), func.sum(Invoice.grand_total)).where(
                Invoice.org_id == org, Invoice.state.in_(states)).group_by(Invoice.currency))).all()]
    pay = [{"status": st, "currency": c, "count": n, "amount": str(a or 0)} for st, c, n, a in (await s.execute(
        select(PaymentInstruction.status, PaymentInstruction.currency, func.count(), func.sum(PaymentInstruction.amount))
        .where(PaymentInstruction.org_id == org).group_by(PaymentInstruction.status, PaymentInstruction.currency))).all()]
    due = [{"currency": c, "due_7d": str(a or 0), "count": n} for c, n, a in (await s.execute(
        select(Invoice.currency, func.count(), func.sum(Invoice.grand_total)).where(
            Invoice.org_id == org, Invoice.state.in_(["pending_approval", "approved", "exception_hold"]),
            Invoice.due_date <= (datetime.now(UTC) + timedelta(days=7)).date()).group_by(Invoice.currency))).all()]
    exc_value = [{"category": cat, "currency": c, "count": n, "amount": str(a or 0)} for cat, c, n, a in (await s.execute(
        select(InvoiceException.category, Invoice.currency, func.count(func.distinct(Invoice.id)),
               func.sum(Invoice.grand_total)).join(Invoice, Invoice.id == InvoiceException.invoice_id).where(
            InvoiceException.org_id == org, InvoiceException.status.in_(["open", "reopened", "info_requested"]),
            InvoiceException.blocking.is_(True)).group_by(InvoiceException.category, Invoice.currency))).all()]
    return {"by_bucket": out, "payments": pay, "due_within_7_days": due, "blocked_value_by_category": exc_value,
            "notice": "SIMULATED PAYMENT — NO MONEY TRANSFERRED. Amounts are per currency; no FX conversion."}


def _pct(col, q):
    return func.percentile_cont(q).within_group(col)


@router.get("/dashboards/ai")
async def dash_ai(days: int = 30, dep: Dep = requires("ai.read")):
    s, ctx = dep
    since = _since(days)
    cond = [AIInvocation.org_id == ctx.org_id, AIInvocation.created_at >= since]
    groups = [{"provider": pr, "model": m, "mode": mo, "task": t, "calls": n,
               "failed": f, "input_tokens": it or 0, "output_tokens": ot or 0, "cost_usd": str(c or 0),
               "latency_p50_ms": round(p50 or 0, 1), "latency_p95_ms": round(p95 or 0, 1)}
              for pr, m, mo, t, n, f, it, ot, c, p50, p95 in (await s.execute(
                  select(AIInvocation.provider, AIInvocation.model, AIInvocation.mode, AIInvocation.task, func.count(),
                         func.sum(case((AIInvocation.status != "succeeded", 1), else_=0)),
                         func.sum(AIInvocation.input_tokens), func.sum(AIInvocation.output_tokens),
                         func.sum(AIInvocation.cost_usd), _pct(AIInvocation.duration_ms, 0.5),
                         _pct(AIInvocation.duration_ms, 0.95)).where(*cond)
                  .group_by(AIInvocation.provider, AIInvocation.model, AIInvocation.mode, AIInvocation.task))).all()]
    daily = [{"day": d.isoformat(), "calls": n, "cost_usd": str(c or 0)} for d, n, c in (await s.execute(
        select(func.date_trunc("day", AIInvocation.created_at).label("d"), func.count(), func.sum(AIInvocation.cost_usd))
        .where(*cond).group_by("d").order_by("d"))).all()]
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    month_cost = (await s.execute(select(func.coalesce(func.sum(AIInvocation.cost_usd), 0)).where(
        AIInvocation.org_id == ctx.org_id, AIInvocation.created_at >= month_start))).scalar_one()
    per_invoice = (await s.execute(select(func.avg(func.coalesce(AIInvocation.cost_usd, 0))).where(
        *cond, AIInvocation.invoice_id.is_not(None)))).scalar_one()
    mcp = [{"tool": t, "status": st, "count": n, "latency_p50_ms": round(p50 or 0, 1)} for t, st, n, p50 in (
        await s.execute(select(MCPToolCall.tool, MCPToolCall.status, func.count(), _pct(MCPToolCall.duration_ms, 0.5))
                        .where(MCPToolCall.org_id == ctx.org_id, MCPToolCall.created_at >= since)
                        .group_by(MCPToolCall.tool, MCPToolCall.status))).all()]
    runs = dict((await s.execute(select(AgentRun.status, func.count()).where(
        AgentRun.org_id == ctx.org_id, AgentRun.started_at >= since).group_by(AgentRun.status))).all())
    st = provider_status()
    return {"window_days": days, "provider": st, "by_model_task": groups, "daily": daily,
            "month_to_date_cost_usd": str(month_cost), "monthly_limit_usd": st["monthly_cost_limit_usd"],
            "avg_cost_per_invoice_call_usd": str(round(per_invoice or 0, 6)), "mcp_tools": mcp, "agent_runs": runs,
            "cost_note": "Costs are estimates from token counts and the configured price table unless the provider "
                         "reports cost. DEMO invocations are free and are not model responses."}


@router.get("/dashboards/workflow")
async def dash_workflow(days: int = 30, dep: Dep = requires("invoice.read")):
    """Stage latency (seconds) computed from the append-only workflow event history."""
    s, ctx = dep
    since = _since(days)
    first = (select(WorkflowEvent.invoice_id, WorkflowEvent.to_state, func.min(WorkflowEvent.created_at).label("at"))
             .where(WorkflowEvent.org_id == ctx.org_id, WorkflowEvent.created_at >= since)
             .group_by(WorkflowEvent.invoice_id, WorkflowEvent.to_state).subquery())
    a, b = first.alias("a"), first.alias("b")
    stages = [("received", "extracted"), ("extracted", "matched"), ("received", "pending_approval"),
              ("pending_approval", "approved"), ("approved", "payment_submitted"), ("received", "completed")]
    out = []
    for src, dst in stages:
        secs = func.extract("epoch", b.c.at - a.c.at)
        n, p50, p95, avg = (await s.execute(select(func.count(), _pct(secs, 0.5), _pct(secs, 0.95), func.avg(secs))
                                            .select_from(a).join(b, and_(a.c.invoice_id == b.c.invoice_id))
                                            .where(a.c.to_state == src, b.c.to_state == dst))).one()
        out.append({"from": src, "to": dst, "invoices": n, "p50_s": round(float(p50 or 0), 2),
                    "p95_s": round(float(p95 or 0), 2), "avg_s": round(float(avg or 0), 2)})
    transitions = [{"from": f, "to": t, "count": n} for f, t, n in (await s.execute(
        select(WorkflowEvent.from_state, WorkflowEvent.to_state, func.count()).where(
            WorkflowEvent.org_id == ctx.org_id, WorkflowEvent.created_at >= since)
        .group_by(WorkflowEvent.from_state, WorkflowEvent.to_state).order_by(func.count().desc()))).all()]
    return {"window_days": days, "stages": out, "transitions": transitions}


# --- offline evaluation --------------------------------------------------------------------------------------------

@router.post("/evaluations")
async def run_eval(dep: Dep = requires("evaluation.run")):
    s, ctx = dep
    ids = await evaluation.run_evaluation(ctx.org_id, started_by=str(ctx.user.id))
    await audit(s, "evaluation.completed", "evaluation", "demo-labelled-v1", details={"runs": [str(i) for i in ids]})
    rows = (await s.execute(select(EvaluationRun).where(EvaluationRun.id.in_(ids)))).scalars().all()
    return [row(r) for r in rows]


@router.get("/evaluations")
async def list_evals(p: Page = PageDep, dep: Dep = requires("ai.read")):
    s, ctx = dep
    cond = [EvaluationRun.org_id == ctx.org_id]
    total = (await s.execute(select(func.count()).select_from(EvaluationRun).where(*cond))).scalar_one()
    rows = (await s.execute(select(EvaluationRun).where(*cond).order_by(EvaluationRun.created_at.desc())
                            .limit(p.limit).offset(p.offset))).scalars().all()
    return page([row(r, exclude={"per_case"}) for r in rows], total, p)


@router.get("/evaluations/{run_id}")
async def get_eval(run_id: uuid.UUID, dep: Dep = requires("ai.read")):
    s, ctx = dep
    r = (await s.execute(select(EvaluationRun).where(EvaluationRun.id == run_id,
                                                     EvaluationRun.org_id == ctx.org_id))).scalar_one_or_none()
    if not r:
        raise NotFound("evaluation not found")
    return row(r)
