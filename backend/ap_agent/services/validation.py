"""Deterministic financial validation (Decimal only). Every evaluation persists its rounding and tax policy."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import ExtractedField, ExtractionRun, Invoice, Organization, ValidationResult, ValidationRun
from . import exceptions as exc_svc
from .exceptions import Evidence, Finding
from .extraction.parsing import ISO_CURRENCIES
from .policy import merged, quantum, rnd, rounding_policy_record
from .suppliers import SupplierResolution


@dataclass
class Check:
    code: str
    status: str  # pass | fail | warn | skip
    severity: str
    message: str
    category: str | None = None
    line_no: int | None = None
    expected: str | None = None
    actual: str | None = None
    difference: str | None = None
    calculation: str | None = None
    evidence: list[Evidence] = field(default_factory=list)
    blocking: bool = True


async def field_evidence(session: AsyncSession, inv: Invoice) -> dict[str, Evidence]:
    run = (await session.execute(select(ExtractionRun).where(ExtractionRun.invoice_id == inv.id,
                                                             ExtractionRun.status == "succeeded")
                                 .order_by(ExtractionRun.started_at.desc()).limit(1))).scalar_one_or_none()
    if not run:
        return {}
    rows = (await session.execute(select(ExtractedField).where(ExtractedField.run_id == run.id))).scalars().all()
    return {r.field_path: Evidence(ref=r.evidence_ref or f"inv:{r.field_path}", source_type="invoice_document",
                                   label=r.field_path, value=r.value, page_no=r.page_no, bbox=r.bbox) for r in rows}


def _m(v: Decimal | None) -> str:
    return "—" if v is None else f"{v:,.4f}".rstrip("0").rstrip(".") if v % 1 else f"{v:,.2f}"


def run_checks(inv: Invoice, org: Organization, resolution: SupplierResolution, ev: dict[str, Evidence],
               today: date | None = None) -> tuple[list[Check], dict, dict]:
    pol = merged(org.settings)
    today = today or date.today()
    cur = inv.currency
    rp = rounding_policy_record(cur, pol)
    line_tol, head_tol = Decimal(rp["line_tolerance"]), Decimal(rp["header_tolerance"])
    tax = pol["tax"]
    checks: list[Check] = []

    def e(*paths: str) -> list[Evidence]:
        return [ev.get(p) or Evidence(ref=f"inv:{p}", source_type="invoice", label=p) for p in paths]

    # --- required fields
    req = [("supplier_name", inv.supplier_name), ("invoice_number", inv.invoice_number),
           ("invoice_date", inv.invoice_date), ("currency", inv.currency), ("grand_total", inv.grand_total)]
    missing = [f for f, v in req if v in (None, "")]
    valid_lines = [ln for ln in inv.lines if ln.quantity is not None and (ln.unit_price is not None or ln.line_total is not None)]
    if not valid_lines:
        missing.append("line_items")
    po_req = pol["po_policy"]["required"]
    exempt = pol["po_policy"].get("exempt_below_amount")
    if po_req and exempt and inv.grand_total is not None and inv.grand_total < Decimal(str(exempt)):
        po_req = False
    checks.append(Check("required.fields", "fail" if missing else "pass", "medium",
                        f"Missing required fields: {', '.join(missing)}" if missing else "All required fields present",
                        "missing_required_fields", evidence=e(*[f"header.{m}" for m in missing if m != "line_items"])))
    if po_req and not inv.po_number:
        checks.append(Check("required.po_reference", "fail", "high", "Tenant policy requires a PO reference",
                            "missing_po", evidence=e("header.po_number")))

    # --- currency
    if cur and cur not in ISO_CURRENCIES:
        checks.append(Check("currency.valid", "fail", "high", f"{cur} is not a recognised ISO 4217 currency",
                            "currency_mismatch", evidence=e("header.currency")))
    elif cur:
        checks.append(Check("currency.valid", "pass", "low", f"{cur} recognised"))

    # --- dates
    d = pol["dates"]
    if inv.invoice_date:
        if inv.invoice_date > today + timedelta(days=d["max_future_days"]):
            checks.append(Check("date.future", "fail", "medium", f"Invoice date {inv.invoice_date} is in the future",
                                "manual_verification_required", evidence=e("header.invoice_date")))
        elif inv.invoice_date < today - timedelta(days=d["max_age_days"]):
            checks.append(Check("date.too_old", "warn", "medium", f"Invoice date {inv.invoice_date} is older than "
                                f"{d['max_age_days']} days", "manual_verification_required", blocking=False,
                                evidence=e("header.invoice_date")))
        else:
            checks.append(Check("date.invoice_date", "pass", "low", "Invoice date within accepted window"))
        if inv.due_date and inv.due_date < inv.invoice_date:
            checks.append(Check("date.due_before_invoice", "fail", "medium", "Due date is before the invoice date",
                                "manual_verification_required", evidence=e("header.due_date", "header.invoice_date")))
        elif inv.due_date and resolution.supplier:
            terms = resolution.supplier.payment_terms_days
            exp = inv.invoice_date + timedelta(days=terms)
            delta = (inv.due_date - exp).days
            st = "warn" if abs(delta) > d["due_date_terms_tolerance_days"] else "pass"
            checks.append(Check("date.due_vs_terms", st, "low", f"Due date {inv.due_date} vs supplier terms net {terms} "
                                f"({exp})", None, expected=str(exp), actual=str(inv.due_date),
                                difference=f"{delta} days", blocking=False, evidence=e("header.due_date")))

    # --- line arithmetic
    computed_sub = Decimal("0")
    computed_tax = Decimal("0")
    line_tax_known = True
    for i, ln in enumerate(sorted(inv.lines, key=lambda x: x.line_no)):
        p = f"lines[{i}]"
        if ln.quantity is None or ln.unit_price is None:
            line_tax_known = False
            if ln.line_total is not None:
                computed_sub += ln.line_total
            continue
        disc = ln.discount or Decimal("0")
        expected = rnd(ln.quantity * ln.unit_price - disc, cur, pol)
        calc = f"{_m(ln.quantity)} × {_m(ln.unit_price)}" + (f" − {_m(disc)}" if disc else "") + f" = {_m(expected)}"
        if ln.line_total is None:
            checks.append(Check("arith.line_total_missing", "warn", "low", f"Line {ln.line_no}: no printed line total; "
                                f"computed {_m(expected)}", None, ln.line_no, blocking=False, calculation=calc))
            computed_sub += expected
        else:
            diff = ln.line_total - expected
            ok = abs(diff) <= line_tol
            checks.append(Check("arith.line_total", "pass" if ok else "fail", "high",
                                f"Line {ln.line_no}: {'line total matches' if ok else 'line total differs from quantity × price'}",
                                None if ok else "arithmetic_inconsistency", ln.line_no, _m(expected), _m(ln.line_total),
                                _m(diff), calc, e(f"{p}.quantity", f"{p}.unit_price", f"{p}.line_total")))
            computed_sub += ln.line_total
        if tax["enabled"]:
            if ln.tax_rate is not None:
                allowed = {Decimal(r) for r in tax["allowed_rates"]}
                if ln.tax_rate not in allowed:
                    checks.append(Check("tax.rate_allowed", "fail", "medium", f"Line {ln.line_no}: tax rate {ln.tax_rate}% "
                                        f"is not in the tenant's configured rates", "invalid_tax", ln.line_no,
                                        ", ".join(tax["allowed_rates"]), str(ln.tax_rate), evidence=e(f"{p}.tax_rate")))
                base = ln.line_total if ln.line_total is not None else expected
                exp_tax = rnd(base * ln.tax_rate / Decimal(100), cur, pol)
                computed_tax += exp_tax
                if ln.tax_amount is not None:
                    tdiff = ln.tax_amount - exp_tax
                    ok = abs(tdiff) <= quantum(cur) * tax["tolerance_minor_units"]
                    checks.append(Check("tax.line_amount", "pass" if ok else "fail", "medium",
                                        f"Line {ln.line_no}: tax amount {'consistent' if ok else 'inconsistent'} with rate",
                                        None if ok else "invalid_tax", ln.line_no, _m(exp_tax), _m(ln.tax_amount),
                                        _m(tdiff), f"{_m(base)} × {ln.tax_rate}% = {_m(exp_tax)}",
                                        e(f"{p}.tax_rate", f"{p}.tax_amount")))
            elif ln.tax_amount is not None:
                computed_tax += ln.tax_amount
            else:
                line_tax_known = False

    # --- header arithmetic
    if inv.subtotal is not None and inv.lines:
        diff = inv.subtotal - computed_sub
        ok = abs(diff) <= head_tol
        checks.append(Check("arith.subtotal", "pass" if ok else "fail", "high",
                            "Subtotal equals sum of line totals" if ok else "Subtotal differs from the sum of line totals",
                            None if ok else "arithmetic_inconsistency", None, _m(computed_sub), _m(inv.subtotal), _m(diff),
                            "Σ line totals = " + _m(computed_sub), e("header.subtotal")))
    sub = inv.subtotal if inv.subtotal is not None else computed_sub
    disc = inv.discount_total or Decimal("0")
    ship = inv.shipping_total or Decimal("0")
    if tax["enabled"] and inv.tax_total is not None and line_tax_known and computed_tax:
        diff = inv.tax_total - computed_tax
        ok = abs(diff) <= quantum(cur) * tax["tolerance_minor_units"] * max(1, len(inv.lines))
        checks.append(Check("tax.total", "pass" if ok else "fail", "medium",
                            "Tax total consistent with line tax" if ok else "Tax total inconsistent with line tax",
                            None if ok else "invalid_tax", None, _m(computed_tax), _m(inv.tax_total), _m(diff),
                            "Σ line tax = " + _m(computed_tax), e("header.tax_total")))
    taxed = (inv.tax_total or Decimal("0")) > 0
    if tax["enabled"] and taxed and tax["require_supplier_tax_id_when_taxed"] and not inv.supplier_tax_id:
        checks.append(Check("tax.supplier_tax_id", "fail", "medium", "Tax is charged but no supplier tax id is printed",
                            "invalid_tax", evidence=e("header.supplier_tax_id", "header.tax_total")))
    if inv.grand_total is not None:
        expected_total = rnd(sub - disc + ship + (inv.tax_total or Decimal("0")), cur, pol)
        diff = inv.grand_total - expected_total
        ok = abs(diff) <= head_tol
        calc = f"{_m(sub)} − {_m(disc)} + {_m(ship)} + {_m(inv.tax_total or Decimal('0'))} = {_m(expected_total)}"
        checks.append(Check("arith.grand_total", "pass" if ok else "fail", "high",
                            "Grand total = subtotal − discount + shipping + tax" if ok else
                            "Grand total does not equal subtotal − discount + shipping + tax",
                            None if ok else "arithmetic_inconsistency", None, _m(expected_total), _m(inv.grand_total),
                            _m(diff), calc, e("header.grand_total", "header.subtotal", "header.tax_total")))
        if inv.grand_total <= 0:
            checks.append(Check("amount.positive", "fail", "high", "Invoice total is not positive (credit note?)",
                                "manual_verification_required", evidence=e("header.grand_total")))

    # --- supplier
    if not resolution.supplier:
        checks.append(Check("supplier.exists", "fail", "high", f"Supplier '{inv.supplier_name or '?'}' not found in the "
                            "supplier master (matched on tax id, identifiers and exact names only)", "unknown_supplier",
                            evidence=e("header.supplier_name", "header.supplier_tax_id")))
    else:
        s = resolution.supplier
        checks.append(Check("supplier.exists", "pass", "low", f"Resolved to supplier {s.code} by {resolution.basis}",
                            evidence=[Evidence(f"supplier:{s.code}", "supplier_master", "supplier", s.name)]))
        from .suppliers import verify as verify_supplier

        for issue in resolution.issues + verify_supplier(s, inv):
            cat = issue.get("category", "manual_verification_required")
            checks.append(Check(f"supplier.{issue['code']}", "fail", "high", issue["message"], cat,
                                evidence=[Evidence(f"supplier:{s.code}", "supplier_master", "supplier", s.name),
                                          *e("header.supplier_tax_id")]))
    return checks, rp, {k: tax[k] for k in ("enabled", "allowed_rates", "require_supplier_tax_id_when_taxed",
                                           "tolerance_minor_units", "disclaimer")}


async def persist(session: AsyncSession, inv: Invoice, checks: list[Check], rp: dict, tp: dict) -> ValidationRun:
    failed = [c for c in checks if c.status == "fail" and c.blocking]
    run = ValidationRun(org_id=inv.org_id, invoice_id=inv.id, invoice_version=inv.current_version, passed=not failed,
                        rounding_policy=rp, tax_policy=tp,
                        summary={"pass": sum(c.status == "pass" for c in checks),
                                 "fail": sum(c.status == "fail" for c in checks),
                                 "warn": sum(c.status == "warn" for c in checks)})
    session.add(run)
    await session.flush()
    for c in checks:
        session.add(ValidationResult(org_id=inv.org_id, run_id=run.id, check_code=c.code, status=c.status,
                                     severity=c.severity, line_no=c.line_no, message=c.message, expected=c.expected,
                                     actual=c.actual, difference=c.difference, calculation=c.calculation,
                                     evidence=[{"ref": x.ref, "label": x.label, "value": x.value, "page_no": x.page_no,
                                                "bbox": x.bbox} for x in c.evidence]))
    raised = []
    for c in checks:
        if c.status in ("fail", "warn") and c.category:
            raised.append(await exc_svc.raise_finding(session, inv, Finding(
                category=c.category, description=c.message, line_no=c.line_no, blocking=c.blocking and c.status == "fail",
                dedupe_key=f"{c.code}:{c.line_no or ''}", severity=c.severity if c.status == "warn" else None,
                deterministic_result={"check": c.code, "expected": c.expected, "actual": c.actual,
                                      "difference": c.difference, "calculation": c.calculation},
                evidence=c.evidence), "validation"))
    await exc_svc.reconcile_source(session, inv, "validation", raised)
    return run


def blocking_failures(checks: list[Check]) -> list[Check]:
    return [c for c in checks if c.status == "fail" and c.blocking]


async def latest_run(session: AsyncSession, invoice_id: uuid.UUID) -> ValidationRun | None:
    return (await session.execute(select(ValidationRun).where(ValidationRun.invoice_id == invoice_id)
                                  .order_by(ValidationRun.created_at.desc()).limit(1))).scalar_one_or_none()
