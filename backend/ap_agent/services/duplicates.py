"""Duplicate-invoice detection. Final decisions are deterministic.

Confirmed duplicate: identical document SHA-256 in the tenant, or the definitive business key
(supplier, normalized invoice number, billing entity) is already held by another live invoice. The business key is
claimed through a UNIQUE constraint (payable_keys), so two concurrent uploads cannot both become payable.

Potential duplicate: weighted, explainable signal score with tenant thresholds. Potential duplicates are routed to a
human; they are never auto-rejected.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import and_, delete, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..errors import InvalidInput, NotFound, PolicyViolation
from ..models import Document, DuplicateCandidate, Invoice, PayableKey
from . import exceptions as exc_svc
from .exceptions import Evidence, Finding
from .extraction.parsing import normalize_name
from .policy import merged

DEAD_STATES = {"cancelled", "rejected"}


def _lev(a: str, b: str) -> int:
    if a == b:
        return 0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1]


def _line_sig(inv: Invoice) -> set[tuple]:
    return {((ln.sku or normalize_name(ln.description))[:40], str(ln.quantity)) for ln in inv.lines}


def score(inv: Invoice, other: Invoice, pol: dict) -> tuple[float, list[dict]]:
    signals: list[dict] = []
    total = 0.0

    def add(name: str, weight: float, detail: str):
        nonlocal total
        total += weight
        signals.append({"signal": name, "weight": weight, "detail": detail})

    if inv.supplier_id and inv.supplier_id == other.supplier_id:
        add("same_supplier", 0.15, "same supplier master record")
    elif normalize_name(inv.supplier_name) and normalize_name(inv.supplier_name) == normalize_name(other.supplier_name):
        add("same_supplier_name", 0.1, "same normalized supplier name")
    a, b = inv.invoice_number_norm or "", other.invoice_number_norm or ""
    if a and b:
        if a == b:
            add("same_invoice_number", 0.35, f"normalized invoice number {a}")
        elif _lev(a, b) <= 2 or (len(a) > 3 and (a in b or b in a)):
            add("similar_invoice_number", 0.2, f"{inv.invoice_number} ~ {other.invoice_number}")
    if inv.grand_total is not None and other.grand_total is not None and inv.currency == other.currency:
        tol = Decimal(pol["amount_tolerance_pct"]) / 100
        if inv.grand_total == other.grand_total:
            add("same_amount", 0.25, f"{inv.currency} {inv.grand_total}")
        elif other.grand_total and abs(inv.grand_total - other.grand_total) <= abs(other.grand_total) * tol:
            add("similar_amount", 0.12, f"{inv.grand_total} vs {other.grand_total}")
        add("same_currency", 0.03, inv.currency or "")
    if inv.invoice_date and other.invoice_date:
        days = abs((inv.invoice_date - other.invoice_date).days)
        if days == 0:
            add("same_invoice_date", 0.12, str(inv.invoice_date))
        elif days <= pol["date_window_days"]:
            add("close_invoice_date", 0.05, f"{days} days apart")
    s1, s2 = _line_sig(inv), _line_sig(other)
    if s1 and s2:
        j = len(s1 & s2) / len(s1 | s2)
        if j >= 0.5:
            add("similar_lines", round(0.15 * j, 3), f"line overlap {j:.0%}")
    return round(min(total, 1.0), 3), signals


async def check(session: AsyncSession, inv: Invoice, settings: dict) -> tuple[str, list[DuplicateCandidate]]:
    pol = merged(settings)["duplicates"]
    found: list[DuplicateCandidate] = []
    await session.execute(delete(DuplicateCandidate).where(DuplicateCandidate.invoice_id == inv.id,
                                                           DuplicateCandidate.review_status == "open"))
    doc = await session.get(Document, inv.document_id)

    # 1. identical file content
    same_file = (await session.execute(select(Invoice).join(Document, Document.id == Invoice.document_id).where(
        Invoice.org_id == inv.org_id, Invoice.id != inv.id, Document.sha256 == doc.sha256,
        Invoice.received_at < inv.received_at, Invoice.state.notin_(DEAD_STATES)))).scalars().all()
    for other in same_file:
        found.append(DuplicateCandidate(org_id=inv.org_id, invoice_id=inv.id, candidate_invoice_id=other.id, score=1.0,
                                        classification="confirmed_duplicate",
                                        signals=[{"signal": "identical_file_sha256", "weight": 1.0,
                                                  "detail": doc.sha256}]))

    # 2. definitive business key, claimed through a unique constraint
    if inv.supplier_id and inv.invoice_number_norm:
        await session.execute(delete(PayableKey).where(PayableKey.invoice_id == inv.id))
        be = normalize_name(inv.billing_entity)
        res = await session.execute(insert(PayableKey).values(
            id=uuid.uuid4(), org_id=inv.org_id, invoice_id=inv.id, supplier_id=inv.supplier_id,
            invoice_number_norm=inv.invoice_number_norm,
            billing_entity_norm=be).on_conflict_do_nothing().returning(PayableKey.id))
        if res.scalar_one_or_none() is None:
            holder = (await session.execute(select(PayableKey).where(
                PayableKey.org_id == inv.org_id, PayableKey.supplier_id == inv.supplier_id,
                PayableKey.invoice_number_norm == inv.invoice_number_norm, PayableKey.billing_entity_norm == be)))\
                .scalar_one()
            if holder.invoice_id not in {c.candidate_invoice_id for c in found}:
                found.append(DuplicateCandidate(
                    org_id=inv.org_id, invoice_id=inv.id, candidate_invoice_id=holder.invoice_id, score=1.0,
                    classification="confirmed_duplicate",
                    signals=[{"signal": "business_key", "weight": 1.0,
                              "detail": f"supplier + invoice number {inv.invoice_number} + billing entity "
                                        f"'{inv.billing_entity or ''}' already registered"}]))

    # 3. potential duplicates by weighted signals (pairs a human already dismissed are not re-flagged)
    dismissed = set((await session.execute(select(DuplicateCandidate.candidate_invoice_id).where(
        DuplicateCandidate.invoice_id == inv.id, DuplicateCandidate.review_status == "dismissed"))).scalars().all())
    if not found:
        cond = [Invoice.org_id == inv.org_id, Invoice.id != inv.id, Invoice.state.notin_(DEAD_STATES)]
        alt = []
        if inv.supplier_id:
            alt.append(Invoice.supplier_id == inv.supplier_id)
        if inv.grand_total is not None:
            alt.append(and_(Invoice.grand_total == inv.grand_total, Invoice.currency == inv.currency))
        if inv.invoice_number_norm:
            alt.append(Invoice.invoice_number_norm == inv.invoice_number_norm)
        if alt:
            for other in (await session.execute(select(Invoice).where(*cond, or_(*alt)).limit(50))).scalars().all():
                if other.id in dismissed:
                    continue
                sc, sig = score(inv, other, pol)
                if sc >= pol["review_threshold"]:
                    found.append(DuplicateCandidate(
                        org_id=inv.org_id, invoice_id=inv.id, candidate_invoice_id=other.id, score=sc, signals=sig,
                        classification="potential_duplicate" if sc >= pol["potential_threshold"] else "requires_review"))
    for c in found:
        session.add(c)
    await session.flush()

    status = "not_duplicate"
    if any(c.classification == "confirmed_duplicate" for c in found):
        status = "confirmed_duplicate"
    elif any(c.classification == "potential_duplicate" for c in found):
        status = "potential_duplicate"
    elif found:
        status = "requires_review"
    inv.duplicate_status = status
    raised = []
    for c in found:
        other = await session.get(Invoice, c.candidate_invoice_id)
        cat = "duplicate_invoice" if c.classification == "confirmed_duplicate" else "potential_duplicate"
        raised.append(await exc_svc.raise_finding(session, inv, Finding(
            category=cat, dedupe_key=str(other.id),
            severity="medium" if c.classification == "requires_review" else None,
            description=f"{'Duplicate of' if cat == 'duplicate_invoice' else 'Possible duplicate of'} {other.reference} "
                        f"({other.invoice_number or 'no number'}, {other.currency or ''} {other.grand_total or ''}, "
                        f"state {other.state}). Score {c.score:.2f}.",
            deterministic_result={"score": c.score, "classification": c.classification, "signals": c.signals,
                                  "candidate_invoice_id": str(other.id), "thresholds": pol},
            evidence=[Evidence(f"invoice:{other.reference}", "prior_invoice", "candidate invoice", other.invoice_number),
                      *[Evidence(f"dup:{s['signal']}", "duplicate_signal", s["signal"], s["detail"]) for s in c.signals]]),
            "duplicate"))
    await exc_svc.reconcile_source(session, inv, "duplicate", raised)
    return status, found


async def review(session: AsyncSession, org_id: uuid.UUID, candidate_id: uuid.UUID, decision: str, note: str,
                 user_id: uuid.UUID) -> DuplicateCandidate:
    """Human duplicate review. confirm → the newer invoice is cancelled; dismiss → only for potential duplicates."""
    from . import workflow

    c = (await session.execute(select(DuplicateCandidate).where(DuplicateCandidate.id == candidate_id,
                                                                DuplicateCandidate.org_id == org_id)
                                 .with_for_update())).scalar_one_or_none()
    if not c:
        raise NotFound("duplicate candidate not found")
    if c.review_status != "open":
        raise PolicyViolation("candidate already reviewed")
    if not note.strip():
        raise InvalidInput("a review note is required")
    inv = await session.get(Invoice, c.invoice_id)
    if decision == "dismiss" and c.classification == "confirmed_duplicate":
        raise PolicyViolation("a confirmed duplicate (same file or business key) cannot be dismissed; correct the "
                              "invoice number/supplier if it was mis-extracted, or confirm and cancel")
    if decision not in ("confirm", "dismiss"):
        raise InvalidInput("decision must be confirm or dismiss")
    c.review_status = "confirmed" if decision == "confirm" else "dismissed"
    c.reviewed_by, c.review_note, c.reviewed_at = user_id, note, datetime.now(UTC)
    excs = (await session.execute(select(exc_svc.InvoiceException).where(
        exc_svc.InvoiceException.invoice_id == inv.id, exc_svc.InvoiceException.dedupe_key == str(c.candidate_invoice_id),
        exc_svc.InvoiceException.category.in_(["duplicate_invoice", "potential_duplicate"]),
        exc_svc.InvoiceException.status != "resolved"))).scalars().all()
    for e in excs:
        prev = e.status
        e.status, e.resolved_by, e.resolved_at = "resolved", user_id, datetime.now(UTC)
        e.resolution_note = f"Duplicate review: {decision}. {note}"
        session.add(exc_svc.ExceptionEvent(org_id=org_id, exception_id=e.id, action="resolve", from_status=prev,
                                           to_status="resolved", actor_id=str(user_id), actor_type="user",
                                           note=e.resolution_note))
    await audit(session, f"duplicate.{decision}", "invoice", inv.id, invoice_id=inv.id,
                details={"candidate": str(c.candidate_invoice_id), "classification": c.classification,
                         "score": c.score})
    if decision == "confirm":
        await session.execute(delete(PayableKey).where(PayableKey.invoice_id == inv.id))
        inv.duplicate_status = "confirmed_duplicate"
        if inv.state not in workflow.TERMINAL:
            await workflow.transition(session, inv, "cancelled", trigger="duplicate_confirmed", actor_id=str(user_id),
                                      actor_type="user", reason=f"Confirmed duplicate of another invoice: {note}",
                                      evidence_refs=[f"invoice:{c.candidate_invoice_id}"])
    else:
        remaining = (await session.execute(select(DuplicateCandidate).where(
            DuplicateCandidate.invoice_id == inv.id, DuplicateCandidate.review_status == "open"))).scalars().all()
        if not remaining:
            inv.duplicate_status = "not_duplicate"
    return c
