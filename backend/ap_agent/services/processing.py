"""Invoice processing orchestration. Deterministic code owns every state change.

The worker calls `run(org_id, invoice_id)`, which advances the invoice one workflow step per database transaction
(scan → extract → validate + duplicates → match → request approval) so that each step is durable and a crash resumes
from the last committed state. AI is used only inside extraction (field proposals with evidence) and never decides
validation, duplicates, matching, approval or payment.
"""

from __future__ import annotations

import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from integration_core import TenantContext, tenant_scope
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..db import tenant_session
from ..models import Document, ExtractedField, ExtractionCorrection, ExtractionRun, Invoice, Organization
from . import approvals, duplicates, matching, queue, suppliers, validation, workflow
from . import exceptions as exc_svc
from .exceptions import Evidence, Finding
from .extraction.pipeline import run_extraction
from .extraction.parsing import normalize_name
from .invoices import new_version
from .policy import merged
from .scanning import get_scanner, may_proceed
from .storage import read_original

log = logging.getLogger("ap_agent.processing")
WORKER = "invoice-worker"
DEV_BYPASS_FLAG = "NOT_MALWARE_SCANNED_DEV_BYPASS"
INJECTION_FLAG = "SUSPICIOUS_INSTRUCTIONS_IN_DOCUMENT"
STEP_STATES = {"received", "scan_pending", "extracting", "extracted", "validated", "matched"}


def _flag(inv: Invoice, flag: str, on: bool = True) -> None:
    flags = [f for f in (inv.risk_flags or []) if f != flag]
    inv.risk_flags = flags + [flag] if on else flags


# --- individual steps ------------------------------------------------------------------------------------------

async def step_scan(session: AsyncSession, inv: Invoice) -> None:
    doc = await session.get(Document, inv.document_id)
    data = read_original(inv.org_id, doc.storage_key, doc.sha256)
    outcome = await get_scanner().scan(data)
    doc.scan_status, doc.scan_engine, doc.scan_detail = outcome.status, outcome.engine, outcome.detail[:500]
    doc.scanned_at = datetime.now(UTC)
    allowed, reason = may_proceed(outcome.status)
    await audit(session, "document.scanned", "document", doc.id, invoice_id=inv.id, actor_id=WORKER,
                actor_type="worker", details={"status": outcome.status, "engine": outcome.engine,
                                              "allowed": allowed, "reason": reason})
    if not allowed:
        f = await exc_svc.raise_finding(session, inv, Finding(
            category="malware_scan_blocked", dedupe_key="scan",
            description=f"Malware scan status '{outcome.status}' ({outcome.engine}): {reason}. {outcome.detail}",
            deterministic_result={"status": outcome.status, "engine": outcome.engine, "detail": outcome.detail}),
            "scan")
        await exc_svc.reconcile_source(session, inv, "scan", [f])
        await workflow.transition(session, inv, "scan_blocked", trigger="scan_completed", actor_id=WORKER,
                                  actor_type="worker", reason=reason)
        return
    _flag(inv, DEV_BYPASS_FLAG, outcome.status != "clean")
    await exc_svc.reconcile_source(session, inv, "scan", [])
    await workflow.transition(session, inv, "extracting", trigger="scan_completed", actor_id=WORKER,
                              actor_type="worker", reason=reason)


async def step_extract(session: AsyncSession, inv: Invoice) -> None:
    out = await run_extraction(session, inv, WORKER)
    injection = await exc_svc.raise_finding(session, inv, Finding(
        category="manual_verification_required", dedupe_key="injection",
        description="The document contains text that looks like instructions to an automated system ("
                    + "; ".join(out.injection_phrases[:5]) + "). It was treated as data and ignored; a reviewer must "
                    "verify the invoice and its payment details against trusted records.",
        deterministic_result={"phrases": out.injection_phrases[:20]},
        evidence=[Evidence(f"text:{p[:60]}", "document_text", "suspicious phrase", p[:200]) for p in out.injection_phrases[:5]]),
        "content_screen") if out.injection_phrases else None
    await exc_svc.reconcile_source(session, inv, "content_screen", [injection] if injection else [])
    _flag(inv, INJECTION_FLAG, bool(out.injection_phrases))
    if not out.run.raw_output:
        f = await exc_svc.raise_finding(session, inv, Finding(
            category="unreadable_document", dedupe_key="unreadable",
            description=f"No usable extraction: {out.run.error or 'document unreadable'} "
                        f"(methods: {', '.join(out.doc.methods) or 'none'}, characters: {out.doc.char_count}).",
            deterministic_result={"methods": out.doc.methods, "chars": out.doc.char_count, "error": out.run.error}),
            "extraction")
        await exc_svc.reconcile_source(session, inv, "extraction", [f])
        await workflow.transition(session, inv, "extraction_failed", trigger="extraction_completed", actor_id=WORKER,
                                  actor_type="worker", reason=out.run.error or "unreadable")
        await workflow.transition(session, inv, "exception_hold", trigger="extraction_failed", actor_id=WORKER,
                                  actor_type="worker", reason="document requires manual handling")
        return
    await exc_svc.reconcile_source(session, inv, "extraction", [])
    await workflow.transition(session, inv, "extracted", trigger="extraction_completed", actor_id=WORKER,
                              actor_type="worker",
                              reason=f"{out.run.mode} via {out.run.provider}; mean confidence {out.mean_confidence:.2f}",
                              evidence_refs=[f"extraction_run:{out.run.id}"])


def _corroborated(f: ExtractedField, res) -> bool:
    """A low-confidence supplier name is corroborated when the supplier was resolved deterministically by tax id and
    the extracted name equals the master name or a registered alias (master data, not a model, confirms it)."""
    if f.field_path != "header.supplier_name" or not res or not res.supplier or res.basis != "tax_id" or not f.evidence_verified:
        return False
    s = res.supplier
    names = {normalize_name(s.name), normalize_name(s.legal_name)} | {
        i.value_normalized for i in s.identifiers if i.id_type == "alias"}
    return normalize_name(f.value) in names


async def review_findings(session: AsyncSession, inv: Invoice, res=None) -> list:
    """Fields the extractor was unsure about (low confidence or evidence not verified) block until a person corrects
    or confirms them (a correction with the same value counts as confirmation)."""
    run = (await session.execute(select(ExtractionRun).where(ExtractionRun.invoice_id == inv.id,
                                                             ExtractionRun.status == "succeeded")
                                 .order_by(ExtractionRun.started_at.desc()).limit(1))).scalar_one_or_none()
    if not run:
        return []
    flagged = (await session.execute(select(ExtractedField).where(ExtractedField.run_id == run.id,
                                                                  ExtractedField.needs_review.is_(True)))).scalars().all()
    reviewed = set((await session.execute(select(ExtractionCorrection.field_path).where(
        ExtractionCorrection.invoice_id == inv.id, ExtractionCorrection.created_at >= run.started_at))).scalars().all())
    pending = [f for f in flagged if f.field_path not in reviewed and not _corroborated(f, res)]
    if not pending:
        return []
    return [await exc_svc.raise_finding(session, inv, Finding(
        category="low_extraction_confidence", dedupe_key=f"run:{run.id}",
        description=f"{len(pending)} extracted field(s) need review: "
                    + ", ".join(f"{f.field_path} (confidence {f.confidence:.2f}"
                                + ("" if f.evidence_verified else ", evidence not found in document") + ")"
                                for f in pending[:12]),
        deterministic_result={"threshold": 0.75, "fields": [f.field_path for f in pending]},
        evidence=[Evidence(f.evidence_ref or f"field:{f.field_path}", "extracted_field", f.field_path, f.value,
                           f.page_no, f.bbox) for f in pending[:12]]), "extraction_review")]


def assess_risk(inv: Invoice, open_exc: list, settings: dict) -> None:
    pol = merged(settings)
    sev = {e.severity for e in open_exc}
    high = ("critical" in sev or "high" in sev or INJECTION_FLAG in (inv.risk_flags or [])
            or inv.duplicate_status in ("potential_duplicate", "confirmed_duplicate"))
    high_value = inv.grand_total is not None and inv.grand_total >= Decimal(pol["risk"]["high_value_amount"])
    _flag(inv, "HIGH_VALUE", high_value)
    _flag(inv, "NON_PO", not inv.po_number)
    if high or (high_value and not inv.po_id):
        inv.risk_level = "high"
    elif sev or high_value or (inv.extraction_confidence or 0) < 0.85 or DEV_BYPASS_FLAG in (inv.risk_flags or []):
        inv.risk_level = "medium"
    else:
        inv.risk_level = "low"


async def step_evaluate(session: AsyncSession, inv: Invoice, org: Organization) -> None:
    """extracted → validated|validation_failed (+duplicate check) → matching → matched|exception_hold."""
    res = await suppliers.resolve(session, inv)
    new_sid = res.supplier.id if res.supplier else None
    if new_sid != inv.supplier_id:
        inv.supplier_id = new_sid
        await new_version(session, inv, "supplier_resolution", WORKER)
    ev = await validation.field_evidence(session, inv)
    checks, rp, tp = validation.run_checks(inv, org, res, ev)
    vrun = await validation.persist(session, inv, checks, rp, tp)
    await exc_svc.reconcile_source(session, inv, "extraction_review", await review_findings(session, inv, res))
    dup_status, _ = await duplicates.check(session, inv, org.settings)
    if validation.blocking_failures(checks):
        await workflow.transition(session, inv, "validation_failed", trigger="validation_completed", actor_id=WORKER,
                                  actor_type="worker", reason=f"{len(validation.blocking_failures(checks))} blocking check(s) failed",
                                  evidence_refs=[f"validation_run:{vrun.id}"])
    else:
        await workflow.transition(session, inv, "validated", trigger="validation_completed", actor_id=WORKER,
                                  actor_type="worker", reason="all blocking checks passed",
                                  evidence_refs=[f"validation_run:{vrun.id}"])
        await workflow.transition(session, inv, "matching", trigger="matching_started", actor_id=WORKER,
                                  actor_type="worker")
        mrun = await matching.match(session, inv, org.settings)
        blocking = await exc_svc.open_blocking(session, inv.id)
        if not blocking:
            assess_risk(inv, await _open(session, inv), org.settings)
            await workflow.transition(session, inv, "matched", trigger="matching_completed", actor_id=WORKER,
                                      actor_type="worker", reason=f"match status {mrun.status}",
                                      evidence_refs=[f"match_run:{mrun.id}"])
            await approvals.request_approval(session, inv, org.settings, actor_id=WORKER, actor_type="worker",
                                             note="Automatic approval routing after successful validation and matching")
            return
        await workflow.transition(session, inv, "exception_hold", trigger="matching_completed", actor_id=WORKER,
                                  actor_type="worker", reason=f"{len(blocking)} blocking exception(s)",
                                  evidence_refs=[f"match_run:{mrun.id}"])
        assess_risk(inv, await _open(session, inv), org.settings)
        return
    await workflow.transition(session, inv, "exception_hold", trigger="validation_failed", actor_id=WORKER,
                              actor_type="worker", reason=f"duplicate status {dup_status}")
    assess_risk(inv, await _open(session, inv), org.settings)


async def _open(session: AsyncSession, inv: Invoice) -> list:
    return list((await session.execute(select(exc_svc.InvoiceException).where(
        exc_svc.InvoiceException.invoice_id == inv.id, exc_svc.InvoiceException.status != "resolved"))).scalars().all())


# --- driver ------------------------------------------------------------------------------------------------------

async def advance(session: AsyncSession, inv: Invoice, org: Organization) -> bool:
    """Run one step for the invoice's current state. Returns True if another step should follow."""
    st = inv.state
    if st == "received":
        await workflow.transition(session, inv, "scan_pending", trigger="intake_completed", actor_id=WORKER,
                                  actor_type="worker")
    elif st == "scan_pending":
        await step_scan(session, inv)
    elif st == "extracting":
        await step_extract(session, inv)
    elif st == "extracted":
        await step_evaluate(session, inv, org)
    else:
        return False
    return inv.state in STEP_STATES - {"validated", "matched"}


async def run(org_id: uuid.UUID, invoice_id: uuid.UUID, *, max_steps: int = 10) -> str:
    with tenant_scope(TenantContext(tenant_id=str(org_id), actor_id=WORKER, actor_type="worker")):
        state = "?"
        for _ in range(max_steps):
            async with tenant_session(org_id) as session:
                inv = (await session.execute(select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == org_id)
                                             .with_for_update(key_share=True))).scalar_one()
                org = await session.get(Organization, org_id)
                more = await advance(session, inv, org)
                state = inv.state
            if not more:
                break
        return state


async def recheck(session: AsyncSession, inv: Invoice, *, actor_id: str, actor_type: str, reason: str,
                  reextract: bool = False) -> None:
    """Operator-requested re-evaluation after corrections, master-data changes or exception resolution."""
    target = "extracting" if reextract else "extracted"
    if inv.state == "scan_blocked":
        target = "scan_pending"
    await approvals.invalidate(session, inv, f"re-check requested: {reason}", actor_id, actor_type)
    if inv.state != target:
        await workflow.transition(session, inv, target, trigger="recheck_requested", actor_id=actor_id,
                                  actor_type=actor_type, reason=reason)
    await queue.enqueue(session, inv.org_id, "process_invoice", {"invoice_id": str(inv.id)},
                        dedupe_key=f"process:{inv.id}")
    await audit(session, "invoice.recheck_requested", "invoice", inv.id, invoice_id=inv.id, actor_id=actor_id,
                actor_type=actor_type, details={"target": target, "reason": reason[:300], "version": inv.current_version})
