"""Exception management. Exceptions are raised only by deterministic services (or a human); AI may draft
explanations but can never open, resolve or reopen an exception."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..errors import InvalidInput, NotFound, PolicyViolation
from ..models import ExceptionEvent, ExceptionEvidence, Invoice, InvoiceException

CATEGORIES: dict[str, tuple[str, str, str]] = {
    # category: (default severity, title, recommended next step)
    "missing_po": ("high", "Missing purchase order", "Ask the requester for the PO number or attach the invoice to an "
                   "existing PO; non-PO spend needs explicit approval."),
    "amount_mismatch": ("high", "Amount does not match purchase order", "Compare the invoice line with the PO price and "
                        "contract; request a credit note or a PO change from the buyer."),
    "duplicate_invoice": ("critical", "Duplicate invoice", "Confirm the earlier invoice is the payable original and "
                          "cancel this one."),
    "potential_duplicate": ("high", "Potential duplicate invoice", "Compare with the candidate invoice; dismiss only if "
                            "they are distinct supplies."),
    "unknown_supplier": ("high", "Unknown supplier", "Verify the supplier identity and onboard it through master data "
                         "before processing."),
    "blocked_supplier": ("critical", "Blocked or inactive supplier", "Do not pay. Contact procurement/vendor management."),
    "invalid_tax": ("medium", "Invalid or inconsistent tax", "Check the tax rate and amounts against the tenant tax "
                    "policy and the supplier's registration; request a corrected invoice if needed."),
    "currency_mismatch": ("high", "Currency mismatch", "Confirm the contractual currency; no automatic FX conversion is "
                          "performed."),
    "unreadable_document": ("high", "Unreadable document", "Request a legible copy or key the invoice manually."),
    "missing_required_fields": ("medium", "Missing required fields", "Correct the extracted fields from the document."),
    "arithmetic_inconsistency": ("high", "Arithmetic inconsistency", "Verify line and total arithmetic; request a "
                                 "corrected invoice if the document itself is wrong."),
    "po_quantity_mismatch": ("high", "Quantity exceeds PO", "Check for over-billing or a missing PO amendment."),
    "price_variance": ("medium", "Price variance", "Confirm the agreed price with the buyer."),
    "missing_goods_receipt": ("high", "Missing goods receipt", "Ask the receiving team to post the goods receipt."),
    "insufficient_received_quantity": ("high", "Invoiced quantity exceeds received quantity",
                                       "Wait for the remaining receipt or request a corrected invoice."),
    "unsupported_format": ("medium", "Unsupported invoice format", "Request the invoice as PDF, PNG, JPEG or TIFF."),
    "low_extraction_confidence": ("medium", "Extraction confidence too low", "Review the highlighted fields against the "
                                  "original document and correct them."),
    "conflicting_extracted_values": ("medium", "Conflicting extracted values", "Resolve which printed value is correct."),
    "malware_scan_blocked": ("critical", "Malware scan blocked processing", "Do not open the file. Request a clean copy."),
    "finance_system_failure": ("high", "Finance system failure", "Retry submission after the finance system recovers."),
    "manual_verification_required": ("high", "Manual verification required", "A reviewer must verify this invoice "
                                     "against the source records before it can proceed."),
}
SEVERITY_ORDER = {"low": 0, "medium": 1, "high": 2, "critical": 3}


@dataclass
class Evidence:
    ref: str
    source_type: str
    label: str
    value: str | None = None
    page_no: int | None = None
    bbox: list | None = None


@dataclass
class Finding:
    category: str
    description: str
    severity: str | None = None
    line_no: int | None = None
    dedupe_key: str = ""
    deterministic_result: dict = field(default_factory=dict)
    evidence: list[Evidence] = field(default_factory=list)
    blocking: bool = True
    title: str | None = None


async def raise_finding(session: AsyncSession, inv: Invoice, f: Finding, source: str, actor: str = "system",
                        actor_type: str = "system") -> InvoiceException:
    if f.category not in CATEGORIES:
        raise ValueError(f"unknown exception category {f.category}")
    sev, title, action = CATEGORIES[f.category]
    existing = (await session.execute(select(InvoiceException).where(
        InvoiceException.invoice_id == inv.id, InvoiceException.category == f.category,
        InvoiceException.dedupe_key == f.dedupe_key, InvoiceException.status != "resolved"))).scalar_one_or_none()
    if not existing:
        # A human resolution stands for exactly the condition it was given for; if the re-check produces the same
        # result it is not re-opened. A changed result (different description) opens a new exception.
        settled = (await session.execute(select(InvoiceException).where(
            InvoiceException.invoice_id == inv.id, InvoiceException.category == f.category,
            InvoiceException.dedupe_key == f.dedupe_key, InvoiceException.status == "resolved",
            InvoiceException.resolved_by.is_not(None), InvoiceException.description == f.description)
            .order_by(InvoiceException.resolved_at.desc()).limit(1))).scalar_one_or_none()
        if settled:
            return settled
    if existing:
        existing.description, existing.deterministic_result = f.description, f.deterministic_result
        existing.evidence.clear()
        exc = existing
    else:
        exc = InvoiceException(org_id=inv.org_id, invoice_id=inv.id, invoice_line_no=f.line_no, category=f.category,
                               severity=f.severity or sev, blocking=f.blocking, status="open", source=source,
                               dedupe_key=f.dedupe_key, title=f.title or title, description=f.description,
                               deterministic_result=f.deterministic_result, recommended_action=action, evidence=[])
        session.add(exc)
        await session.flush()
        session.add(ExceptionEvent(org_id=inv.org_id, exception_id=exc.id, action="created", to_status="open",
                                   actor_id=actor, actor_type=actor_type, note=f.description[:1000]))
        await audit(session, "exception.created", "exception", exc.id, invoice_id=inv.id,
                    details={"category": f.category, "severity": exc.severity, "source": source})
    for e in f.evidence:
        exc.evidence.append(ExceptionEvidence(org_id=inv.org_id, ref=e.ref, source_type=e.source_type, label=e.label,
                                              value=e.value, page_no=e.page_no, bbox=e.bbox))
    await session.flush()
    return exc


async def reconcile_source(session: AsyncSession, inv: Invoice, source: str, current: list[InvoiceException]) -> None:
    """After a deterministic re-check, open exceptions from the same source that no longer reproduce are closed by the
    system with an explicit history event (never by AI)."""
    keep = {e.id for e in current}
    stale = (await session.execute(select(InvoiceException).where(
        InvoiceException.invoice_id == inv.id, InvoiceException.source == source,
        InvoiceException.status.in_(["open", "reopened", "info_requested"])))).scalars().all()
    for e in stale:
        if e.id not in keep:
            prev = e.status
            e.status, e.resolved_at = "resolved", datetime.now(UTC)
            e.resolution_note = "Condition no longer reproduces after deterministic re-check."
            session.add(ExceptionEvent(org_id=inv.org_id, exception_id=e.id, action="auto_cleared_by_recheck",
                                       from_status=prev, to_status="resolved", actor_id="system", actor_type="system",
                                       note=e.resolution_note))


async def open_blocking(session: AsyncSession, invoice_id: uuid.UUID) -> list[InvoiceException]:
    return list((await session.execute(select(InvoiceException).where(
        InvoiceException.invoice_id == invoice_id, InvoiceException.blocking.is_(True),
        InvoiceException.status != "resolved"))).scalars().all())


async def act(session: AsyncSession, org_id: uuid.UUID, exception_id: uuid.UUID, action: str, note: str,
              user_id: uuid.UUID) -> InvoiceException:
    exc = (await session.execute(select(InvoiceException).where(InvoiceException.id == exception_id,
                                                                InvoiceException.org_id == org_id)
                                 .with_for_update())).scalar_one_or_none()
    if not exc:
        raise NotFound("exception not found")
    if not note.strip():
        raise InvalidInput("a note is required")
    transitions = {"note": None, "request_info": "info_requested", "resolve": "resolved", "reopen": "reopened",
                   "confirm_draft": "open", "discard_draft": "resolved"}
    if action not in transitions:
        raise InvalidInput(f"unknown action {action}")
    to = transitions[action]
    if (exc.status == "draft") != action.endswith("_draft") and action != "note":
        raise PolicyViolation("drafts can only be confirmed or discarded" if exc.status == "draft"
                              else "only draft exceptions can be confirmed or discarded")
    if action == "confirm_draft":
        exc.blocking, exc.title = True, exc.title.removeprefix("[Draft] ")
    if action == "discard_draft":
        exc.resolution_note, exc.resolved_by, exc.resolved_at = f"Draft discarded: {note}", user_id, datetime.now(UTC)
    if action == "resolve" and exc.status == "resolved":
        raise PolicyViolation("exception already resolved")
    if action == "reopen" and exc.status != "resolved":
        raise PolicyViolation("only resolved exceptions can be reopened")
    if action == "resolve" and exc.category in {"duplicate_invoice", "malware_scan_blocked"}:
        raise PolicyViolation("this exception is resolved through its dedicated review (duplicate / rescan)")
    prev = exc.status
    if to:
        exc.status = to
    if action == "resolve":
        exc.resolution_note, exc.resolved_by, exc.resolved_at = note, user_id, datetime.now(UTC)
    if action == "reopen":
        exc.resolved_at = exc.resolved_by = None
    session.add(ExceptionEvent(org_id=org_id, exception_id=exc.id, action=action, from_status=prev, to_status=to or prev,
                               actor_id=str(user_id), actor_type="user", note=note[:4000]))
    await audit(session, f"exception.{action}", "exception", exc.id, invoice_id=exc.invoice_id,
                details={"from": prev, "to": to or prev, "category": exc.category})
    return exc
