"""Deterministic PO and goods-receipt (three-way) matching with tenant tolerance policies.

Line pairing uses only validated identifiers: printed PO line reference, SKU, or an exact normalized description. An
AI suggestion may be stored for unmatched lines, but it is advisory and never changes a match result.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import GoodsReceipt, GRLine, Invoice, MatchLine, MatchRun, POLine, PurchaseOrder
from . import exceptions as exc_svc
from .exceptions import Evidence, Finding
from .extraction.parsing import normalize_name
from .policy import merged, rnd

ACTIVE_UNCOMMITTED = {"pending_approval", "approved", "approval_expired"}


@dataclass
class LineCalc:
    ordered: Decimal
    received: Decimal
    committed: Decimal
    pending_other: Decimal


async def find_po(session: AsyncSession, org_id: uuid.UUID, po_number: str | None) -> PurchaseOrder | None:
    if not po_number:
        return None
    po = (await session.execute(select(PurchaseOrder).where(PurchaseOrder.org_id == org_id,
                                                            PurchaseOrder.po_number == po_number.strip()))).scalar_one_or_none()
    if po:
        return po
    # tolerate formatting differences (PO-1001 vs PO1001) with a normalized exact comparison
    norm = "".join(ch for ch in po_number.upper() if ch.isalnum())
    pos = (await session.execute(select(PurchaseOrder).where(PurchaseOrder.org_id == org_id))).scalars().all()
    return next((p for p in pos if "".join(ch for ch in p.po_number.upper() if ch.isalnum()) == norm), None)


async def received_qty(session: AsyncSession, po_line_id: uuid.UUID) -> tuple[Decimal, list[GoodsReceipt]]:
    rows = (await session.execute(select(GRLine, GoodsReceipt).join(GoodsReceipt, GoodsReceipt.id == GRLine.receipt_id)
                                  .where(GRLine.po_line_id == po_line_id, GoodsReceipt.status == "posted"))).all()
    total = sum((gl.quantity_received - gl.quantity_returned for gl, _ in rows), Decimal("0"))
    return total, [gr for _, gr in rows]


async def pending_other_qty(session: AsyncSession, inv: Invoice, po_line_id: uuid.UUID) -> Decimal:
    """Quantity on other invoices awaiting approval/payment for the same PO line (not yet committed)."""
    latest = (select(MatchRun.invoice_id, func.max(MatchRun.created_at).label("mx")).group_by(MatchRun.invoice_id)
              .subquery())
    q = (select(func.coalesce(func.sum(MatchLine.matched_qty), 0))
         .join(MatchRun, MatchRun.id == MatchLine.run_id)
         .join(latest, (latest.c.invoice_id == MatchRun.invoice_id) & (latest.c.mx == MatchRun.created_at))
         .join(Invoice, Invoice.id == MatchRun.invoice_id)
         .where(MatchLine.po_line_id == po_line_id, Invoice.id != inv.id, Invoice.state.in_(ACTIVE_UNCOMMITTED)))
    return Decimal((await session.execute(q)).scalar_one())


def _pair(inv_line, po_lines: list[POLine], used: set) -> tuple[POLine | None, str]:
    if inv_line.po_line_ref:
        for pl in po_lines:
            if str(pl.line_no) == inv_line.po_line_ref and pl.id not in used:
                return pl, "po_line_ref"
    if inv_line.sku:
        for pl in po_lines:
            if pl.sku and pl.sku.upper() == inv_line.sku.upper() and pl.id not in used:
                return pl, "sku"
    d = normalize_name(inv_line.description)
    if d:
        for pl in po_lines:
            if normalize_name(pl.description) == d and pl.id not in used:
                return pl, "description_exact"
    return None, "unmatched"


async def match(session: AsyncSession, inv: Invoice, settings: dict) -> MatchRun:
    pol = merged(settings)
    mp = pol["matching"]
    tol_pct, tol_abs = Decimal(mp["price_tolerance_pct"]), Decimal(mp["price_tolerance_abs"])
    qty_tol_pct, amt_tol = Decimal(mp["qty_tolerance_pct"]), Decimal(mp["amount_tolerance_abs"])
    findings: list[Finding] = []
    po = await find_po(session, inv.org_id, inv.po_number)
    run = MatchRun(org_id=inv.org_id, invoice_id=inv.id, invoice_version=inv.current_version, po_id=po.id if po else None,
                   status="matched", tolerance_policy={**mp, "rounding": pol["rounding"]["mode"]}, totals={}, lines=[])
    session.add(run)
    await session.flush()
    inv_ev = Evidence(f"inv:header.po_number", "invoice", "PO number on invoice", inv.po_number)

    if not inv.po_number:
        run.status, run.explanation = "no_po", "Invoice carries no PO reference."
        if pol["po_policy"]["required"]:
            findings.append(Finding("missing_po", "Invoice has no purchase-order reference and policy requires one.",
                                    dedupe_key="no_po", evidence=[inv_ev]))
    elif not po:
        run.status, run.explanation = "po_not_found", f"PO {inv.po_number} does not exist for this organization."
        findings.append(Finding("missing_po", f"PO {inv.po_number} printed on the invoice was not found.",
                                dedupe_key="po_not_found", evidence=[inv_ev]))
    if po:
        po_ev = Evidence(f"po:{po.po_number}", "purchase_order", "purchase order", f"{po.currency} status={po.status}")
        inv.po_id = po.id
        if po.status in ("cancelled", "closed"):
            findings.append(Finding("manual_verification_required", f"PO {po.po_number} is {po.status}.",
                                    dedupe_key="po_status", evidence=[inv_ev, po_ev],
                                    deterministic_result={"po_status": po.status}))
        if inv.supplier_id and po.supplier_id != inv.supplier_id:
            findings.append(Finding("manual_verification_required",
                                    f"PO {po.po_number} belongs to a different supplier than the invoice.",
                                    dedupe_key="po_supplier", evidence=[inv_ev, po_ev]))
        if inv.currency and inv.currency != po.currency:
            findings.append(Finding("currency_mismatch", f"Invoice currency {inv.currency} ≠ PO currency {po.currency}. "
                                    "No FX conversion is performed.", dedupe_key="po_currency",
                                    deterministic_result={"invoice": inv.currency, "po": po.currency},
                                    evidence=[Evidence("inv:header.currency", "invoice", "invoice currency", inv.currency),
                                              po_ev]))
        po_lines = [pl for pl in po.lines]
        used: set = set()
        expected_sub = Decimal("0")
        any_receipt = False
        for ln in sorted(inv.lines, key=lambda x: x.line_no):
            pl, basis = _pair(ln, po_lines, used)
            ml = MatchLine(org_id=inv.org_id, run_id=run.id, invoice_line_id=ln.id, invoice_line_no=ln.line_no,
                           match_basis=basis, invoice_qty=ln.quantity, actual_price=ln.unit_price,
                           receipt_status="not_received", status="unmatched", tolerance_applied={}, evidence=[])
            run.lines.append(ml)
            lref = f"inv:lines[{ln.line_no - 1}]"
            if not pl:
                findings.append(Finding("amount_mismatch", f"Invoice line {ln.line_no} ('{ln.description}') does not match "
                                        f"any line of PO {po.po_number} by PO line ref, SKU or exact description.",
                                        line_no=ln.line_no, dedupe_key=f"unmatched:{ln.line_no}",
                                        evidence=[Evidence(lref, "invoice", f"invoice line {ln.line_no}", ln.description),
                                                  po_ev]))
                continue
            used.add(pl.id)
            rec, receipts = await received_qty(session, pl.id)
            any_receipt = any_receipt or bool(receipts)
            pending = await pending_other_qty(session, inv, pl.id)
            prev_inv = pl.invoiced_quantity + pending
            qty = ln.quantity or Decimal("0")
            ml.po_line_id, ml.po_line_no = pl.id, pl.line_no
            ml.ordered_qty, ml.received_qty, ml.previously_invoiced_qty = pl.quantity, rec, prev_inv
            ml.remaining_invoiceable_qty = pl.quantity - prev_inv
            ml.remaining_receivable_qty = max(Decimal("0"), pl.quantity - rec)
            ml.expected_price = pl.unit_price
            ml.receipt_status = ("fully_received" if rec >= pl.quantity else "partially_received" if rec > 0
                                 else "not_received")
            ml.matched_qty = qty
            pl_ev = Evidence(f"po:{po.po_number}:l{pl.line_no}", "purchase_order", f"PO line {pl.line_no}",
                             f"qty {pl.quantity} @ {pl.unit_price}")
            gr_ev = [Evidence(f"gr:{gr.gr_number}:l{pl.line_no}", "goods_receipt", f"receipt {gr.gr_number}",
                              str(gr.receipt_date)) for gr in receipts]
            line_ev = Evidence(lref, "invoice", f"invoice line {ln.line_no}", f"qty {ln.quantity} @ {ln.unit_price}")
            ml.evidence = [{"ref": e.ref, "label": e.label, "value": e.value} for e in [line_ev, pl_ev, *gr_ev]]
            statuses = []
            # price
            if ln.unit_price is not None:
                var = ln.unit_price - pl.unit_price
                pct = (var / pl.unit_price * 100) if pl.unit_price else Decimal("0")
                ml.price_variance, ml.price_variance_pct = var, pct.quantize(Decimal("0.0001"))
                allowed = max(tol_abs, pl.unit_price * tol_pct / 100)
                ml.tolerance_applied = {"price_abs": str(tol_abs), "price_pct": str(tol_pct), "price_allowed": str(allowed),
                                        "qty_pct": str(qty_tol_pct), "amount_abs": str(amt_tol)}
                if abs(var) > allowed:
                    statuses.append("price_variance")
                    findings.append(Finding("price_variance", f"Line {ln.line_no}: unit price {ln.unit_price} vs PO "
                                            f"{pl.unit_price} (variance {var:+} / {pct:+.2f}%, allowed ±{allowed}).",
                                            line_no=ln.line_no, dedupe_key=f"price:{ln.line_no}",
                                            deterministic_result={"expected": str(pl.unit_price),
                                                                  "actual": str(ln.unit_price), "variance": str(var),
                                                                  "variance_pct": f"{pct:.2f}", "allowed": str(allowed)},
                                            evidence=[line_ev, pl_ev]))
            # amount vs PO
            exp_amt = rnd(qty * pl.unit_price, inv.currency, pol)
            expected_sub += exp_amt
            if ln.line_total is not None:
                ml.amount_variance = ln.line_total - exp_amt
                if abs(ml.amount_variance) > amt_tol:
                    statuses.append("amount_mismatch")
                    findings.append(Finding("amount_mismatch", f"Line {ln.line_no}: invoiced amount {ln.line_total} vs "
                                            f"expected {exp_amt} (= {qty} × PO price {pl.unit_price}); difference "
                                            f"{ml.amount_variance:+}.", line_no=ln.line_no,
                                            dedupe_key=f"amount:{ln.line_no}",
                                            deterministic_result={"expected": str(exp_amt), "actual": str(ln.line_total),
                                                                  "difference": str(ml.amount_variance),
                                                                  "calculation": f"{qty} × {pl.unit_price} = {exp_amt}",
                                                                  "tolerance_abs": str(amt_tol)},
                                            evidence=[line_ev, pl_ev]))
            # quantity vs PO remaining
            qtol = pl.quantity * qty_tol_pct / 100
            if qty > ml.remaining_invoiceable_qty + qtol:
                statuses.append("over_billed")
                findings.append(Finding("po_quantity_mismatch", f"Line {ln.line_no}: invoiced qty {qty} exceeds remaining "
                                        f"invoiceable qty {ml.remaining_invoiceable_qty} (ordered {pl.quantity}, already "
                                        f"invoiced {prev_inv}).", line_no=ln.line_no, dedupe_key=f"qty_po:{ln.line_no}",
                                        deterministic_result={"ordered": str(pl.quantity), "previously_invoiced": str(prev_inv),
                                                              "remaining": str(ml.remaining_invoiceable_qty),
                                                              "invoiced": str(qty)}, evidence=[line_ev, pl_ev]))
            # three-way: received
            if mp.get("three_way", True):
                available = rec - pl.invoiced_quantity - pending
                if not receipts:
                    statuses.append("not_received")
                    findings.append(Finding("missing_goods_receipt", f"Line {ln.line_no}: no posted goods receipt for PO "
                                            f"line {pl.line_no}.", line_no=ln.line_no, dedupe_key=f"no_gr:{ln.line_no}",
                                            evidence=[line_ev, pl_ev]))
                elif qty > available + qtol:
                    statuses.append("insufficient_receipt")
                    findings.append(Finding("insufficient_received_quantity",
                                            f"Line {ln.line_no}: invoiced qty {qty} exceeds received-and-not-yet-invoiced "
                                            f"qty {available} (received {rec}, already invoiced {pl.invoiced_quantity + pending}).",
                                            line_no=ln.line_no, dedupe_key=f"gr_qty:{ln.line_no}",
                                            blocking=mp["over_receipt_policy"] == "block",
                                            deterministic_result={"received": str(rec), "available": str(available),
                                                                  "invoiced": str(qty)}, evidence=[line_ev, pl_ev, *gr_ev]))
                elif qty < available:
                    statuses.append("partial_invoice")
            ml.status = statuses[0] if statuses and statuses[0] != "partial_invoice" else (
                "matched_partial" if statuses else "matched")
        unmatched_po = [pl.line_no for pl in po_lines if pl.id not in used]
        run.totals = {"expected_subtotal": str(expected_sub), "invoice_subtotal": str(inv.subtotal),
                      "difference": str((inv.subtotal or Decimal("0")) - expected_sub),
                      "po_lines_not_invoiced": unmatched_po, "any_receipt": any_receipt, "currency": inv.currency}
        blocking = [f for f in findings if f.blocking]
        run.status = "mismatch" if blocking else ("matched_with_variance" if findings else "matched")
        run.explanation = (f"{len(inv.lines)} invoice line(s) against PO {po.po_number}: "
                           f"{sum(1 for m in run.lines if m.status.startswith('matched'))} matched, "
                           f"{len(blocking)} blocking discrepancy(ies).")
    inv.match_status = run.status
    raised = [await exc_svc.raise_finding(session, inv, f, "matching") for f in findings]
    await exc_svc.reconcile_source(session, inv, "matching", raised)
    await session.flush()
    return run


async def latest_run(session: AsyncSession, invoice_id: uuid.UUID) -> MatchRun | None:
    return (await session.execute(select(MatchRun).where(MatchRun.invoice_id == invoice_id)
                                  .order_by(MatchRun.created_at.desc()).limit(1))).scalar_one_or_none()
