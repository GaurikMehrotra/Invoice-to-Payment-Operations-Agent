"""Invoices: list, upload, detail (two-pane review payload), document viewer, corrections and operator actions.
The frontend never changes workflow state directly: every action here calls a service that validates the transition."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, File, Form, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..adapters.audit import audit
from ..config import get_settings
from ..errors import InvalidInput, NotFound, PolicyViolation
from ..models import (
    AIExplanation, ApprovalDecision, ApprovalRequest, Document, DocumentPage, DuplicateCandidate, ExceptionEvent,
    ExtractedField, ExtractionCorrection, ExtractionRun, FinanceSubmission, Invoice, InvoiceException, InvoiceVersion,
    MatchRun, PaymentInstruction, Supplier, ValidationResult, ValidationRun, WorkflowEvent,
)
from ..services import approvals, intake, matching, processing, workflow
from ..services.extraction.document import render_page_png
from ..services.invoices import correct_fields, get_invoice
from ..services.payments import SIMULATION_NOTICE
from ..services.storage import read_original
from .common import Dep, Page, PageDep, page, requires, row, ser

router = APIRouter(prefix="/api/invoices", tags=["invoices"])

LIST_COLS = ("id", "reference", "state", "supplier_name", "supplier_id", "invoice_number", "po_number", "invoice_date",
             "due_date", "currency", "grand_total", "risk_level", "risk_flags", "duplicate_status", "match_status",
             "extraction_confidence", "channel", "is_demo", "received_at", "processed_at", "current_version")


def summary(inv: Invoice) -> dict:
    return {k: ser(getattr(inv, k)) for k in LIST_COLS}


@router.get("")
async def list_invoices(state: str | None = None, risk: str | None = None, q: str | None = Query(None, max_length=100),
                        supplier_id: uuid.UUID | None = None, duplicate_status: str | None = None,
                        channel: str | None = None, sort: str = "-received_at", p: Page = PageDep,
                        dep: Dep = requires("invoice.read")):
    s, ctx = dep
    cond = [Invoice.org_id == ctx.org_id]
    if state:
        cond.append(Invoice.state.in_(state.split(",")))
    if risk:
        cond.append(Invoice.risk_level.in_(risk.split(",")))
    if supplier_id:
        cond.append(Invoice.supplier_id == supplier_id)
    if duplicate_status:
        cond.append(Invoice.duplicate_status == duplicate_status)
    if channel:
        cond.append(Invoice.channel == channel)
    if q:
        like = f"%{q}%"
        cond.append(or_(Invoice.reference.ilike(like), Invoice.invoice_number.ilike(like),
                        Invoice.supplier_name.ilike(like), Invoice.po_number.ilike(like)))
    col = {"received_at": Invoice.received_at, "grand_total": Invoice.grand_total, "due_date": Invoice.due_date,
           "reference": Invoice.reference}.get(sort.lstrip("-"), Invoice.received_at)
    total = (await s.execute(select(func.count()).select_from(Invoice).where(*cond))).scalar_one()
    rows = (await s.execute(select(Invoice).where(*cond).order_by(col.desc() if sort.startswith("-") else col)
                            .limit(p.limit).offset(p.offset))).scalars().all()
    return page([summary(i) for i in rows], total, p)


@router.post("/upload")
async def upload(files: list[UploadFile] = File(...), dep: Dep = requires("invoice.upload")):
    s, ctx = dep
    max_b = get_settings().max_upload_bytes
    if len(files) > 20:
        raise InvalidInput("at most 20 files per upload")
    out = []
    for f in files:
        data = await f.read(max_b + 1)
        try:
            async with s.begin_nested():
                inv = await intake.ingest(s, ctx.org_id, data, f.filename or "upload", f.content_type, channel="upload",
                                          channel_ref=None, uploaded_by=ctx.user.id,
                                          uploaded_by_label=ctx.user.full_name)
            out.append({"filename": f.filename, "status": "accepted", "invoice_id": str(inv.id),
                        "reference": inv.reference})
        except InvalidInput as e:
            out.append({"filename": f.filename, "status": "rejected", "reason": e.message})
    return {"results": out}


@router.get("/{invoice_id}")
async def detail(invoice_id: uuid.UUID, dep: Dep = requires("invoice.read")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id)
    doc = await s.get(Document, inv.document_id)
    run = (await s.execute(select(ExtractionRun).where(ExtractionRun.invoice_id == inv.id)
                           .order_by(ExtractionRun.started_at.desc()).limit(1))).scalar_one_or_none()
    fields = (await s.execute(select(ExtractedField).where(ExtractedField.run_id == run.id))).scalars().all() if run else []
    vrun = (await s.execute(select(ValidationRun).where(ValidationRun.invoice_id == inv.id)
                            .order_by(ValidationRun.created_at.desc()).limit(1))).scalar_one_or_none()
    vres = (await s.execute(select(ValidationResult).where(ValidationResult.run_id == vrun.id))).scalars().all() if vrun else []
    mrun = await matching.latest_run(s, inv.id)
    dups = (await s.execute(select(DuplicateCandidate).where(DuplicateCandidate.invoice_id == inv.id)
                            .order_by(DuplicateCandidate.score.desc()))).scalars().all()
    dup_refs = {i.id: i.reference for i in (await s.execute(select(Invoice).where(
        Invoice.id.in_([d.candidate_invoice_id for d in dups])))).scalars()} if dups else {}
    excs = (await s.execute(select(InvoiceException).where(InvoiceException.invoice_id == inv.id)
                            .order_by(InvoiceException.created_at))).scalars().all()
    reqs = (await s.execute(select(ApprovalRequest).where(ApprovalRequest.invoice_id == inv.id)
                            .order_by(ApprovalRequest.created_at.desc()))).scalars().all()
    decs = (await s.execute(select(ApprovalDecision).where(ApprovalDecision.invoice_id == inv.id)
                            .order_by(ApprovalDecision.created_at))).scalars().all()
    pi = (await s.execute(select(PaymentInstruction).where(PaymentInstruction.invoice_id == inv.id))).scalar_one_or_none()
    subs = (await s.execute(select(FinanceSubmission).where(FinanceSubmission.instruction_id == pi.id)
                            .order_by(FinanceSubmission.created_at))).scalars().all() if pi else []
    events = (await s.execute(select(WorkflowEvent).where(WorkflowEvent.invoice_id == inv.id)
                              .order_by(WorkflowEvent.seq))).scalars().all()
    versions = (await s.execute(select(InvoiceVersion).where(InvoiceVersion.invoice_id == inv.id)
                                .order_by(InvoiceVersion.version_no))).scalars().all()
    corrections = (await s.execute(select(ExtractionCorrection).where(ExtractionCorrection.invoice_id == inv.id)
                                   .order_by(ExtractionCorrection.created_at))).scalars().all()
    expl = (await s.execute(select(AIExplanation).where(AIExplanation.invoice_id == inv.id)
                            .order_by(AIExplanation.created_at.desc()).limit(5))).scalars().all()
    supplier = await s.get(Supplier, inv.supplier_id) if inv.supplier_id else None
    wf = await workflow.get_instance(s, inv.id)
    return {
        "invoice": row(inv), "lines": [row(ln) for ln in sorted(inv.lines, key=lambda x: x.line_no)],
        "document": row(doc, exclude={"storage_key"}),
        "supplier": row(supplier, exclude={"content_hash"}) if supplier else None,
        "workflow": {**row(wf), "allowed_next": sorted(workflow.TRANSITIONS.get(wf.state, set())),
                     "terminal": wf.state in workflow.TERMINAL},
        "extraction": {"run": row(run) if run else None, "fields": [row(f) for f in fields]},
        "validation": {"run": row(vrun) if vrun else None, "results": [row(r) for r in vres]},
        "match": {"run": row(mrun, exclude=set()) if mrun else None,
                  "lines": [row(ml) for ml in mrun.lines] if mrun else []},
        "duplicates": [row(d, extra={"candidate_reference": dup_refs.get(d.candidate_invoice_id)}) for d in dups],
        "exceptions": [row(e, extra={"evidence": [row(x) for x in e.evidence]}) for e in excs],
        "approvals": {"requests": [row(r) for r in reqs], "decisions": [row(d) for d in decs]},
        "payment": {"instruction": row(pi) if pi else None, "submissions": [row(x) for x in subs],
                    "notice": SIMULATION_NOTICE},
        "events": [row(e) for e in events], "versions": [row(v) for v in versions],
        "corrections": [row(c) for c in corrections], "explanations": [row(x) for x in expl],
        "permissions": {p: ctx.can(p) for p in ("invoice.correct", "invoice.reprocess", "invoice.cancel",
                                                "approval.request", "approval.decide", "duplicate.review",
                                                "exception.manage", "ai.invoke")},
    }


@router.get("/{invoice_id}/document")
async def original(invoice_id: uuid.UUID, dep: Dep = requires("document.read")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id)
    doc = await s.get(Document, inv.document_id)
    if doc.scan_status == "infected":
        raise PolicyViolation("this file was reported infected and cannot be downloaded")
    data = read_original(ctx.org_id, doc.storage_key, doc.sha256)
    await audit(s, "document.downloaded", "document", doc.id, invoice_id=inv.id)
    return Response(data, media_type=doc.detected_mime, headers={
        "Content-Disposition": f'attachment; filename="{doc.safe_filename}"', "X-Content-Type-Options": "nosniff",
        "Content-Security-Policy": "default-src 'none'; sandbox"})


@router.get("/{invoice_id}/pages/{page_no}/image")
async def page_image(invoice_id: uuid.UUID, page_no: int, dep: Dep = requires("document.read")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id)
    doc = await s.get(Document, inv.document_id)
    if doc.scan_status == "infected":
        raise PolicyViolation("infected documents are not rendered")
    if page_no < 1 or (doc.page_count and page_no > doc.page_count):
        raise NotFound("page not found")
    png, _, _ = render_page_png(read_original(ctx.org_id, doc.storage_key, doc.sha256), doc.detected_mime, page_no)
    return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.get("/{invoice_id}/pages")
async def pages(invoice_id: uuid.UUID, dep: Dep = requires("document.read")):
    """Normalized text per page with line boxes (page units) for highlighting evidence in the viewer."""
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id)
    ps = (await s.execute(select(DocumentPage).where(DocumentPage.document_id == inv.document_id)
                          .order_by(DocumentPage.page_no))).scalars().all()
    seen, out = set(), []
    for p in ps:  # pages may be re-persisted on re-extraction; keep the latest per page number
        if p.page_no in seen:
            continue
        seen.add(p.page_no)
        out.append({"page_no": p.page_no, "width": p.width, "height": p.height, "text_method": p.text_method,
                    "ocr_confidence": p.ocr_confidence,
                    "lines": [{"idx": i, "text": ln[0], "bbox": ln[1:5]} for i, ln in enumerate(p.lines)]})
    return sorted(out, key=lambda x: x["page_no"])


class Correction(BaseModel):
    field_path: str = Field(max_length=80)
    value: str | None = Field(default=None, max_length=500)


class CorrectIn(BaseModel):
    corrections: list[Correction] = Field(min_length=1, max_length=60)
    reason: str = Field(min_length=3, max_length=1000)
    recheck: bool = True


@router.post("/{invoice_id}/corrections")
async def correct(invoice_id: uuid.UUID, body: CorrectIn, dep: Dep = requires("invoice.correct")):
    """A correction creates a new invoice version, invalidates any approval for an older version and re-runs the
    deterministic checks. A correction with the unchanged value confirms a field flagged for review."""
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id, lock=True)
    if inv.state in workflow.TERMINAL or inv.state in ("payment_instruction_prepared", "payment_instruction_submitted"):
        raise PolicyViolation(f"invoice is {inv.state}; it can no longer be corrected")
    if inv.state in ("received", "scan_pending", "extracting", "scan_blocked"):
        raise PolicyViolation("wait for extraction to finish before correcting")
    v = await correct_fields(s, inv, [c.model_dump() for c in body.corrections], body.reason, ctx.user.id)
    if body.recheck:
        await processing.recheck(s, inv, actor_id=str(ctx.user.id), actor_type="user",
                                 reason=f"fields corrected: {body.reason}")
    return {"version": v.version_no, "state": inv.state}


class ActionIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/{invoice_id}/recheck")
async def recheck(invoice_id: uuid.UUID, body: ActionIn, dep: Dep = requires("invoice.reprocess")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id, lock=True)
    await processing.recheck(s, inv, actor_id=str(ctx.user.id), actor_type="user", reason=body.reason)
    return {"state": inv.state}


@router.post("/{invoice_id}/reextract")
async def reextract(invoice_id: uuid.UUID, body: ActionIn, dep: Dep = requires("invoice.reprocess")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id, lock=True)
    await processing.recheck(s, inv, actor_id=str(ctx.user.id), actor_type="user", reason=body.reason, reextract=True)
    return {"state": inv.state}


@router.post("/{invoice_id}/rescan")
async def rescan(invoice_id: uuid.UUID, body: ActionIn, dep: Dep = requires("invoice.reprocess")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id, lock=True)
    if inv.state != "scan_blocked":
        raise PolicyViolation("only scan-blocked invoices can be rescanned")
    await processing.recheck(s, inv, actor_id=str(ctx.user.id), actor_type="user", reason=body.reason)
    return {"state": inv.state}


@router.post("/{invoice_id}/cancel")
async def cancel(invoice_id: uuid.UUID, body: ActionIn, dep: Dep = requires("invoice.cancel")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id, lock=True)
    await approvals.invalidate(s, inv, f"invoice cancelled: {body.reason}", str(ctx.user.id), "user")
    await workflow.transition(s, inv, "cancelled", trigger="cancelled_by_user", actor_id=str(ctx.user.id),
                              actor_type="user", reason=body.reason)
    return {"state": inv.state}


class RequestApprovalIn(BaseModel):
    note: str = Field(default="", max_length=1000)


@router.post("/{invoice_id}/request-approval")
async def request_approval(invoice_id: uuid.UUID, body: RequestApprovalIn, dep: Dep = requires("approval.request")):
    s, ctx = dep
    inv = await get_invoice(s, ctx.org_id, invoice_id, lock=True)
    req = await approvals.request_approval(s, inv, ctx.org.settings, actor_id=str(ctx.user.id), actor_type="user",
                                           note=body.note)
    return row(req)


@router.get("/{invoice_id}/exception-events")
async def exception_events(invoice_id: uuid.UUID, dep: Dep = requires("exception.read")):
    s, ctx = dep
    ids = select(InvoiceException.id).where(InvoiceException.invoice_id == invoice_id,
                                            InvoiceException.org_id == ctx.org_id)
    evs = (await s.execute(select(ExceptionEvent).where(ExceptionEvent.exception_id.in_(ids))
                           .order_by(ExceptionEvent.created_at))).scalars().all()
    return [row(e) for e in evs]


@router.get("/{invoice_id}/match-runs")
async def match_runs(invoice_id: uuid.UUID, dep: Dep = requires("invoice.read")):
    s, ctx = dep
    runs = (await s.execute(select(MatchRun).where(MatchRun.invoice_id == invoice_id, MatchRun.org_id == ctx.org_id)
                            .order_by(MatchRun.created_at.desc()))).scalars().all()
    return [row(r) for r in runs]
