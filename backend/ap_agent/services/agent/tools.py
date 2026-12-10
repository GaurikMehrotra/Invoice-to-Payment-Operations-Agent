"""The five bounded agent tools, shared by the MCP server and the LangGraph investigation agent.

get_invoice · find_purchase_order · compare_receipt · draft_exception · request_approval

Every call goes through `invoke()`, which enforces: authenticated principal (API token or user), tenant isolation, RBAC
permission `mcp.<tool>`, strict input validation (Pydantic, extra fields forbidden), per-principal rate limiting
(Redis, with a durable PostgreSQL fallback), a timeout, idempotency keys for the two write tools, argument redaction,
and an MCPToolCall + audit record for every attempt (including denials).

There is deliberately no tool that approves, rejects, resolves, pays, changes invoice values, runs SQL or shell,
reads files or makes HTTP requests. `request_approval` only *requests* approval; the decision belongs to a human.
`draft_exception` creates a *draft* that has no workflow effect until a human confirms it.
"""

from __future__ import annotations

import asyncio
import time
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Any, Literal

from integration_core import AccessDenied, Principal, TenantContext, tenant_scope
from integration_core.security import redact
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import func, select

from ...adapters.audit import audit
from ...config import get_settings
from ...db import tenant_session
from ...errors import DomainError, NotFound, PolicyViolation
from ...models import (
    ExceptionEvidence, ExtractedField, GoodsReceipt, GRLine, Invoice, InvoiceException, MatchRun, MCPToolCall,
    Organization, PurchaseOrder, Supplier, ValidationResult, ValidationRun,
)
from ...security import rbac
from .. import approvals, matching
from .. import exceptions as exc_svc

TOOLS = ("get_invoice", "find_purchase_order", "compare_receipt", "draft_exception", "request_approval")


@dataclass
class ToolCaller:
    org_id: uuid.UUID
    principal_id: str
    principal_kind: str  # agent | user
    roles: frozenset[str]
    channel: str  # mcp_stdio | mcp_http | agent_graph
    agent_run_id: uuid.UUID | None = None
    correlation_id: str | None = None

    @property
    def principal(self) -> Principal:
        return Principal(id=self.principal_id, tenant_id=str(self.org_id), roles=self.roles, kind=self.principal_kind)


class _In(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class InvoiceRef(_In):
    invoice_id: uuid.UUID | None = None
    reference: str | None = Field(default=None, pattern=r"^INV-\d{6}$")

    @model_validator(mode="after")
    def _one(self):
        if bool(self.invoice_id) == bool(self.reference):
            raise ValueError("provide exactly one of invoice_id or reference")
        return self


class FindPOIn(_In):
    po_number: str | None = Field(default=None, max_length=64)
    invoice_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def _one(self):
        if bool(self.po_number) == bool(self.invoice_id):
            raise ValueError("provide exactly one of po_number or invoice_id")
        return self


class CompareReceiptIn(_In):
    invoice_id: uuid.UUID


class DraftExceptionIn(_In):
    invoice_id: uuid.UUID
    category: Literal[tuple(exc_svc.CATEGORIES)]  # type: ignore[valid-type]
    description: str = Field(min_length=10, max_length=2000)
    evidence_refs: list[str] = Field(min_length=1, max_length=20)
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")


class RequestApprovalIn(_In):
    invoice_id: uuid.UUID
    note: str = Field(default="", max_length=1000)
    idempotency_key: str = Field(min_length=8, max_length=100, pattern=r"^[A-Za-z0-9_.:-]+$")


INPUTS: dict[str, type[_In]] = {"get_invoice": InvoiceRef, "find_purchase_order": FindPOIn,
                                 "compare_receipt": CompareReceiptIn, "draft_exception": DraftExceptionIn,
                                 "request_approval": RequestApprovalIn}
DESCRIPTIONS = {
    "get_invoice": "Read one invoice: header fields, lines, workflow state, duplicate/match status, risk and open "
                   "exceptions. Read-only.",
    "find_purchase_order": "Read a purchase order (by number, or the PO referenced by an invoice) with its lines and "
                           "received quantities. Read-only.",
    "compare_receipt": "Read the latest deterministic three-way comparison (invoice vs PO vs goods receipts) for an "
                       "invoice. Read-only; does not change results.",
    "draft_exception": "Create a DRAFT exception for human review, citing evidence ids from the invoice's evidence. "
                       "Drafts have no workflow effect until a human confirms them.",
    "request_approval": "Request human approval for a matched invoice with no open blocking exceptions. This only "
                        "creates a request; it can never approve or reject.",
}


class ToolError(Exception):
    def __init__(self, status: str, message: str):
        super().__init__(message)
        self.status = status


def _s(v: Any) -> str | None:
    if v is None:
        return None
    return f"{v:.2f}" if isinstance(v, Decimal) and v == v.quantize(Decimal("0.01")) else str(v)


# --- evidence bundle (the only ids an AI output may cite) ---------------------------------------------------------

async def evidence_bundle(session, inv: Invoice) -> list[dict]:
    items: list[dict] = [{"ref": f"invoice:{inv.reference}", "label": "invoice record",
                          "value": f"{inv.supplier_name} {inv.invoice_number} {inv.currency} {_s(inv.grand_total)}"}]
    fields = (await session.execute(select(ExtractedField).where(
        ExtractedField.invoice_id == inv.id, ExtractedField.evidence_ref.is_not(None)))).scalars().all()
    seen = set()
    for f in fields:
        if f.field_path in seen:
            continue
        seen.add(f.field_path)
        items.append({"ref": f.evidence_ref, "label": f"document text for {f.field_path}", "value": f.source_text})
    vrun = (await session.execute(select(ValidationRun).where(ValidationRun.invoice_id == inv.id)
                                  .order_by(ValidationRun.created_at.desc()).limit(1))).scalar_one_or_none()
    if vrun:
        for r in (await session.execute(select(ValidationResult).where(ValidationResult.run_id == vrun.id))).scalars():
            if r.status != "pass":
                items.append({"ref": f"check:{r.check_code}:{r.line_no or 0}", "label": f"validation {r.status}",
                              "value": f"{r.message} (expected {r.expected}, actual {r.actual}, diff {r.difference})"})
    mrun = await matching.latest_run(session, inv.id)
    if mrun:
        for ml in mrun.lines:
            items.append({"ref": f"match_line:{ml.invoice_line_no}", "label": f"three-way match line {ml.status}",
                          "value": f"{ml.status}: invoiced {ml.invoice_qty} @ {ml.actual_price}; PO {ml.ordered_qty} @ "
                                   f"{ml.expected_price}; received {ml.received_qty}"})
    excs = (await session.execute(select(InvoiceException).where(InvoiceException.invoice_id == inv.id,
                                                                 InvoiceException.status != "resolved"))).scalars().all()
    for e in excs:
        items.append({"ref": f"exception:{e.id}", "label": f"{e.category} ({e.severity})", "value": e.description})
        for ev in e.evidence:
            items.append({"ref": ev.ref, "label": ev.label, "value": ev.value})
    if inv.po_id:
        po = await session.get(PurchaseOrder, inv.po_id)
        for ln in po.lines:
            items.append({"ref": f"po_line:{po.po_number}:{ln.line_no}", "label": "PO line",
                          "value": f"{ln.description} qty {ln.quantity} @ {ln.unit_price}"})
    uniq, out = set(), []
    for it in items:
        if it["ref"] and it["ref"] not in uniq:
            uniq.add(it["ref"])
            out.append(it)
    return out


# --- tool implementations -----------------------------------------------------------------------------------------

async def _invoice(session, org_id: uuid.UUID, inv_id: uuid.UUID | None = None, reference: str | None = None) -> Invoice:
    q = select(Invoice).where(Invoice.org_id == org_id)
    q = q.where(Invoice.id == inv_id) if inv_id else q.where(Invoice.reference == reference)
    inv = (await session.execute(q)).scalar_one_or_none()
    if not inv:
        raise NotFound("invoice not found")
    return inv


async def t_get_invoice(session, c: ToolCaller, a: InvoiceRef) -> dict:
    inv = await _invoice(session, c.org_id, a.invoice_id, a.reference)
    excs = (await session.execute(select(InvoiceException).where(InvoiceException.invoice_id == inv.id,
                                                                 InvoiceException.status != "resolved"))).scalars().all()
    return {
        "invoice_id": str(inv.id), "reference": inv.reference, "state": inv.state, "version": inv.current_version,
        "supplier_name": inv.supplier_name, "supplier_resolved": bool(inv.supplier_id),
        "invoice_number": inv.invoice_number, "po_number": inv.po_number, "invoice_date": _s(inv.invoice_date),
        "due_date": _s(inv.due_date), "currency": inv.currency, "subtotal": _s(inv.subtotal),
        "tax_total": _s(inv.tax_total), "grand_total": _s(inv.grand_total), "risk_level": inv.risk_level,
        "risk_flags": inv.risk_flags, "duplicate_status": inv.duplicate_status, "match_status": inv.match_status,
        "extraction_confidence": inv.extraction_confidence,
        "lines": [{"line_no": ln.line_no, "sku": ln.sku, "description": ln.description, "quantity": _s(ln.quantity),
                   "unit_price": _s(ln.unit_price), "tax_rate": _s(ln.tax_rate), "line_total": _s(ln.line_total)}
                  for ln in sorted(inv.lines, key=lambda x: x.line_no)],
        "open_exceptions": [{"id": str(e.id), "category": e.category, "severity": e.severity, "blocking": e.blocking,
                             "status": e.status, "title": e.title} for e in excs],
        "note": "Document text is not included; values are as extracted/corrected and verified by the application.",
    }


async def _po_payload(session, po: PurchaseOrder) -> dict:
    sup = await session.get(Supplier, po.supplier_id)
    lines = []
    for ln in po.lines:
        rec, grs = await matching.received_qty(session, ln.id)
        lines.append({"line_no": ln.line_no, "sku": ln.sku, "description": ln.description, "quantity": _s(ln.quantity),
                      "unit_price": _s(ln.unit_price), "tax_rate": _s(ln.tax_rate), "received_quantity": _s(rec),
                      "goods_receipts": sorted({g.gr_number for g in grs})})
    return {"po_number": po.po_number, "status": po.status, "supplier_code": sup.code if sup else None,
            "supplier_name": sup.name if sup else None, "currency": po.currency, "order_date": _s(po.order_date),
            "total_amount": _s(po.total_amount), "lines": lines}


async def t_find_purchase_order(session, c: ToolCaller, a: FindPOIn) -> dict:
    if a.invoice_id:
        inv = await _invoice(session, c.org_id, a.invoice_id)
        po = await session.get(PurchaseOrder, inv.po_id) if inv.po_id else await matching.find_po(session, c.org_id, inv.po_number)
    else:
        po = await matching.find_po(session, c.org_id, a.po_number)
    if not po:
        return {"found": False, "message": "no purchase order found"}
    return {"found": True, **await _po_payload(session, po)}


async def t_compare_receipt(session, c: ToolCaller, a: CompareReceiptIn) -> dict:
    inv = await _invoice(session, c.org_id, a.invoice_id)
    run = await matching.latest_run(session, inv.id)
    if not run:
        return {"available": False, "message": "no three-way match has been run for this invoice yet"}
    cols = [col.key for col in run.lines[0].__table__.columns] if run.lines else []
    skip = {"id", "org_id", "run_id", "ai_suggestion", "evidence"}
    return {"available": True, "match_run_id": str(run.id), "status": run.status, "invoice_version": run.invoice_version,
            "tolerance_policy": run.tolerance_policy, "totals": run.totals,
            "explanation": getattr(run, "explanation", None),
            "lines": [{k: _s(getattr(ml, k)) if not isinstance(getattr(ml, k), (dict, list)) else getattr(ml, k)
                       for k in cols if k not in skip} for ml in run.lines],
            "note": "Deterministic results computed by the application; authoritative."}


async def t_draft_exception(session, c: ToolCaller, a: DraftExceptionIn) -> dict:
    inv = await _invoice(session, c.org_id, a.invoice_id)
    dedupe = f"draft:{a.idempotency_key}"
    prior = (await session.execute(select(InvoiceException).where(InvoiceException.invoice_id == inv.id,
                                                                  InvoiceException.dedupe_key == dedupe))).scalar_one_or_none()
    if prior:
        return {"exception_id": str(prior.id), "status": prior.status, "replayed": True}
    bundle = {b["ref"]: b for b in await evidence_bundle(session, inv)}
    bad = [r for r in a.evidence_refs if r not in bundle]
    if bad:
        raise ToolError("invalid", f"unknown evidence ids (cite only ids from the invoice evidence): {bad[:5]}")
    sev, title, action = exc_svc.CATEGORIES[a.category]
    exc = InvoiceException(org_id=inv.org_id, invoice_id=inv.id, category=a.category, severity=sev, blocking=False,
                           status="draft", source="agent", dedupe_key=dedupe, title=f"[Draft] {title}",
                           description=a.description, deterministic_result={"drafted_by": c.principal_id},
                           recommended_action=action, evidence=[])
    session.add(exc)
    await session.flush()
    for r in a.evidence_refs:
        b = bundle[r]
        exc.evidence.append(ExceptionEvidence(org_id=inv.org_id, ref=r, source_type="agent_citation",
                                              label=b["label"][:200], value=(b["value"] or "")[:1000]))
    session.add(exc_svc.ExceptionEvent(org_id=inv.org_id, exception_id=exc.id, action="drafted", to_status="draft",
                                       actor_id=c.principal_id, actor_type=c.principal_kind,
                                       note="Drafted by an AI agent; requires human confirmation."))
    await audit(session, "exception.drafted", "exception", exc.id, invoice_id=inv.id, actor_id=c.principal_id,
                actor_type=c.principal_kind, details={"category": a.category, "refs": a.evidence_refs})
    return {"exception_id": str(exc.id), "status": "draft", "replayed": False,
            "note": "Draft only: a human must confirm or discard it."}


async def t_request_approval(session, c: ToolCaller, a: RequestApprovalIn) -> dict:
    inv = (await session.execute(select(Invoice).where(Invoice.id == a.invoice_id, Invoice.org_id == c.org_id)
                                 .with_for_update(key_share=True))).scalar_one_or_none()
    if not inv:
        raise NotFound("invoice not found")
    org = await session.get(Organization, c.org_id)
    req = await approvals.request_approval(session, inv, org.settings, actor_id=c.principal_id,
                                           actor_type=c.principal_kind, note=a.note,
                                           idempotency_key=f"{c.principal_id}:{a.idempotency_key}")
    return {"approval_request_id": str(req.id), "status": req.status, "required_approvals": req.required_approvals,
            "approver_roles": req.approver_roles, "expires_at": req.expires_at.isoformat(),
            "note": "Approval requested. Only an authorised human approver can approve or reject."}


IMPL = {"get_invoice": t_get_invoice, "find_purchase_order": t_find_purchase_order,
        "compare_receipt": t_compare_receipt, "draft_exception": t_draft_exception,
        "request_approval": t_request_approval}


# --- rate limiting ------------------------------------------------------------------------------------------------

_redis = None


async def _rate_limited(c: ToolCaller) -> bool:
    limit = get_settings().mcp_rate_limit_per_minute
    global _redis
    try:
        import redis.asyncio as aioredis

        if _redis is None and get_settings().redis_url:
            _redis = aioredis.from_url(get_settings().redis_url, socket_timeout=0.5)
        if _redis is not None:
            key = f"ap:mcp:rl:{c.org_id}:{c.principal_id}:{int(time.time() // 60)}"
            n = await _redis.incr(key)
            if n == 1:
                await _redis.expire(key, 120)
            return n > limit
    except Exception:  # noqa: BLE001 - fall back to the durable count below
        _redis = None
    async with tenant_session(c.org_id) as s:
        n = (await s.execute(select(func.count()).select_from(MCPToolCall).where(
            MCPToolCall.principal_id == c.principal_id,
            MCPToolCall.created_at > datetime.now(UTC) - timedelta(minutes=1)))).scalar_one()
    return n >= limit


# --- entry point --------------------------------------------------------------------------------------------------

@dataclass
class ToolResult:
    status: str
    data: dict = field(default_factory=dict)
    error: str | None = None


async def invoke(c: ToolCaller, tool: str, args: dict) -> ToolResult:
    t0 = time.perf_counter()
    safe_args = redact(args)
    status, data, error, inv_id = "ok", {}, None, None
    c.correlation_id = c.correlation_id or uuid.uuid4().hex
    ctx = TenantContext(tenant_id=str(c.org_id), actor_id=c.principal_id, actor_type=c.principal_kind,
                        correlation_id=c.correlation_id)
    with tenant_scope(ctx):
        try:
            if tool not in IMPL:
                raise ToolError("invalid", f"unknown tool {tool}")
            try:
                rbac.check(c.principal, f"mcp.{tool}", "invoice")
            except AccessDenied as e:
                raise ToolError("denied", str(e)) from e
            if await _rate_limited(c):
                raise ToolError("rate_limited", "rate limit exceeded; retry later")
            try:
                parsed = INPUTS[tool].model_validate(args)
            except ValidationError as e:
                raise ToolError("invalid", "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}"
                                                     for x in e.errors()[:5])) from e
            inv_id = getattr(parsed, "invoice_id", None)

            async def run():
                async with tenant_session(c.org_id) as session:
                    return await IMPL[tool](session, c, parsed)

            data = await asyncio.wait_for(run(), timeout=get_settings().mcp_tool_timeout_seconds)
        except ToolError as e:
            status, error = e.status, str(e)
        except TimeoutError:
            status, error = "timeout", "tool timed out"
        except (DomainError, PolicyViolation, NotFound) as e:
            status, error = ("not_found" if isinstance(e, NotFound) else "rejected"), getattr(e, "message", str(e))
        except Exception as e:  # noqa: BLE001
            status, error = "error", f"internal error ({type(e).__name__})"
        dur = (time.perf_counter() - t0) * 1000
        summary = {k: data[k] for k in ("reference", "state", "status", "found", "available", "exception_id",
                                        "approval_request_id") if k in data}
        async with tenant_session(c.org_id) as s:
            s.add(MCPToolCall(org_id=c.org_id, tool=tool[:60], principal_id=c.principal_id,
                              principal_kind=c.principal_kind, channel=c.channel, invoice_id=inv_id,
                              arguments=safe_args, result_summary=summary, status=status, error=error,
                              idempotency_key=args.get("idempotency_key") if isinstance(args, dict) else None,
                              duration_ms=dur, correlation_id=c.correlation_id))
            await audit(s, f"tool.{tool}", "tool_call", tool, invoice_id=inv_id, actor_id=c.principal_id,
                        actor_type=c.principal_kind, outcome="success" if status == "ok" else status,
                        details={"channel": c.channel, "status": status, "error": (error or "")[:200]})
    return ToolResult(status, data, error)


def json_schemas() -> dict[str, dict]:
    return {t: INPUTS[t].model_json_schema() for t in TOOLS}
