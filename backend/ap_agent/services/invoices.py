"""Invoice records: creation at intake, applying extraction results, versions and operator corrections."""

from __future__ import annotations

import uuid
from datetime import date
from decimal import Decimal

from integration_core import content_hash
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..errors import InvalidInput, NotFound, PolicyViolation
from ..models import Document, ExtractionCorrection, Invoice, InvoiceLine, InvoiceVersion
from .extraction.parsing import normalize_invoice_number, parse_currency, parse_date, parse_decimal, parse_percent

HEADER_MONEY = ["subtotal", "discount_total", "shipping_total", "tax_total", "grand_total"]
HEADER_TEXT = ["supplier_name", "supplier_tax_id", "invoice_number", "po_number", "billing_entity", "payment_terms"]
HEADER_DATES = ["invoice_date", "due_date"]
LINE_NUM = ["quantity", "unit_price", "discount", "tax_rate", "tax_amount", "line_total"]
LINE_TEXT = ["sku", "description", "unit", "po_line_ref"]
EDITABLE_HEADER = HEADER_TEXT + HEADER_DATES + HEADER_MONEY + ["currency"]


async def next_reference(session: AsyncSession, org_id: uuid.UUID, prefix: str, table) -> str:
    await session.execute(text("SELECT pg_advisory_xact_lock(hashtext(:k))"), {"k": f"ref:{prefix}:{org_id}"})
    n = (await session.execute(select(func.count()).select_from(table).where(table.org_id == org_id))).scalar_one()
    return f"{prefix}-{n + 1:06d}"


async def get_invoice(session: AsyncSession, org_id: uuid.UUID, invoice_id: uuid.UUID, *, lock: bool = False) -> Invoice:
    q = select(Invoice).where(Invoice.id == invoice_id, Invoice.org_id == org_id)
    if lock:
        q = q.with_for_update(key_share=True)  # FOR NO KEY UPDATE: does not block FK checks
    inv = (await session.execute(q)).scalar_one_or_none()
    if not inv:
        raise NotFound("invoice not found")
    return inv


def snapshot(inv: Invoice) -> dict:
    def s(v):
        return None if v is None else str(v)

    return {
        "supplier_id": s(inv.supplier_id), "supplier_name": inv.supplier_name, "supplier_tax_id": inv.supplier_tax_id,
        "invoice_number": inv.invoice_number, "po_number": inv.po_number, "billing_entity": inv.billing_entity,
        "invoice_date": s(inv.invoice_date), "due_date": s(inv.due_date), "currency": inv.currency,
        "payment_terms": inv.payment_terms,
        **{k: s(getattr(inv, k)) for k in HEADER_MONEY},
        "lines": [{"line_no": ln.line_no, **{k: s(getattr(ln, k)) for k in LINE_NUM + LINE_TEXT}}
                  for ln in sorted(inv.lines, key=lambda x: x.line_no)],
    }


async def new_version(session: AsyncSession, inv: Invoice, reason: str, actor: str) -> InvoiceVersion:
    await session.flush()
    await session.refresh(inv, ["lines"])
    snap = snapshot(inv)
    h = content_hash(snap)
    inv.current_version += 1
    inv.content_hash = h
    v = InvoiceVersion(org_id=inv.org_id, invoice_id=inv.id, version_no=inv.current_version, content_hash=h,
                       snapshot=snap, reason=reason, created_by=actor)
    session.add(v)
    await session.flush()
    return v


def apply_values(inv: Invoice, header: dict[str, str | None], lines: list[dict[str, str | None]]) -> None:
    """Deterministically parse printed strings into typed columns. Unparseable values become NULL (and are flagged
    by validation), never guessed."""
    for f in HEADER_TEXT:
        setattr(inv, f, (header.get(f) or None) and header[f][:200])
    inv.invoice_number_norm = normalize_invoice_number(inv.invoice_number)
    for f in HEADER_DATES:
        setattr(inv, f, parse_date(header.get(f)))
    inv.currency = parse_currency(header.get("currency"))
    for f in HEADER_MONEY:
        setattr(inv, f, parse_decimal(header.get(f)))
    # Update lines in place by line number. Clearing and re-adding would make the unit of work INSERT the new rows
    # before DELETEing the orphans, violating UNIQUE (invoice_id, line_no) on corrections and re-extraction.
    existing = {ln.line_no: ln for ln in inv.lines}
    for i, ln in enumerate(lines, start=1):
        values = dict(
            sku=(ln.get("sku") or None), description=(ln.get("description") or None),
            unit=(ln.get("unit") or None), po_line_ref=_line_ref(ln.get("po_line_ref")),
            quantity=parse_decimal(ln.get("quantity")), unit_price=parse_decimal(ln.get("unit_price")),
            discount=parse_decimal(ln.get("discount")), tax_rate=parse_percent(ln.get("tax_rate")),
            tax_amount=parse_decimal(ln.get("tax_amount")), line_total=parse_decimal(ln.get("line_total")))
        if i in existing:
            for k, v in values.items():
                setattr(existing[i], k, v)
        else:
            inv.lines.append(InvoiceLine(org_id=inv.org_id, line_no=i, **values))
    for no, row in existing.items():
        if no > len(lines):
            inv.lines.remove(row)


def _line_ref(v: str | None) -> str | None:
    if not v:
        return None
    d = "".join(c for c in v if c.isdigit())
    return d or None


def current_values(inv: Invoice) -> tuple[dict[str, str | None], list[dict[str, str | None]]]:
    def s(v):
        if v is None:
            return None
        if isinstance(v, date):
            return v.isoformat()
        return str(v)

    header = {f: s(getattr(inv, f)) for f in EDITABLE_HEADER}
    lines = [{k: s(getattr(ln, k)) for k in LINE_NUM + LINE_TEXT} for ln in sorted(inv.lines, key=lambda x: x.line_no)]
    return header, lines


async def correct_fields(session: AsyncSession, inv: Invoice, corrections: list[dict], reason: str,
                         user_id: uuid.UUID) -> InvoiceVersion:
    """Apply operator corrections as a new invoice version. The original extraction run stays untouched."""
    if not reason.strip():
        raise InvalidInput("a correction reason is required")
    header, lines = current_values(inv)
    applied = []
    for c in corrections:
        path, value = c["field_path"], c.get("value")
        if path.startswith("header."):
            f = path.split(".", 1)[1]
            if f not in EDITABLE_HEADER:
                raise InvalidInput(f"field {f} cannot be corrected")
            prev, header[f] = header.get(f), value
        elif path.startswith("lines["):
            idx = int(path[6:path.index("]")])
            f = path.split(".", 1)[1]
            if f not in LINE_NUM + LINE_TEXT:
                raise InvalidInput(f"line field {f} cannot be corrected")
            while len(lines) <= idx:
                lines.append({k: None for k in LINE_NUM + LINE_TEXT})
            prev, lines[idx][f] = lines[idx].get(f), value
        else:
            raise InvalidInput(f"invalid field path {path}")
        if f in ("invoice_date", "due_date") and value and parse_date(value) is None:
            raise InvalidInput(f"{path}: unrecognised date format (use YYYY-MM-DD)")
        if f in HEADER_MONEY + LINE_NUM and value not in (None, "") and parse_decimal(value) is None:
            raise InvalidInput(f"{path}: not a number")
        applied.append((path, prev, value))
    if not applied:
        raise InvalidInput("no corrections supplied")
    apply_values(inv, header, [ln for ln in lines if any(v for v in ln.values())])
    version = await new_version(session, inv, "correction", str(user_id))
    for path, prev, value in applied:
        session.add(ExtractionCorrection(org_id=inv.org_id, invoice_id=inv.id, field_path=path, previous_value=prev,
                                         new_value=value, reason=reason, corrected_by=user_id,
                                         resulting_version=version.version_no))
    await audit(session, "invoice.corrected", "invoice", inv.id, invoice_id=inv.id,
                details={"fields": [p for p, _, _ in applied], "reason": reason[:500], "version": version.version_no})
    return version


async def document_for(session: AsyncSession, inv: Invoice) -> Document:
    doc = await session.get(Document, inv.document_id)
    if not doc or doc.org_id != inv.org_id:
        raise PolicyViolation("document missing")
    return doc


def money(v: Decimal | None) -> str | None:
    return None if v is None else f"{v:.2f}"
