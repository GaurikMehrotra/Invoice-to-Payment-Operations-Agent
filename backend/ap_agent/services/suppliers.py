"""Deterministic supplier resolution and verification against the supplier master. A supplier is never treated as
verified because a model recognised a name: resolution uses tax ids, registered identifiers and exact aliases."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Invoice, Supplier, SupplierIdentifier
from .extraction.parsing import normalize_name, normalize_tax_id


@dataclass
class SupplierResolution:
    supplier: Supplier | None
    basis: str  # tax_id | identifier | alias | name | none
    issues: list[dict] = field(default_factory=list)


async def _by_identifier(session: AsyncSession, org_id: uuid.UUID, id_type: str, value: str) -> Supplier | None:
    row = (await session.execute(select(SupplierIdentifier).where(
        SupplierIdentifier.org_id == org_id, SupplierIdentifier.id_type == id_type,
        SupplierIdentifier.value_normalized == value))).scalar_one_or_none()
    return await session.get(Supplier, row.supplier_id) if row else None


async def resolve(session: AsyncSession, inv: Invoice) -> SupplierResolution:
    org = inv.org_id
    tax = normalize_tax_id(inv.supplier_tax_id)
    if tax:
        s = await _by_identifier(session, org, "tax_id", tax)
        if s:
            return SupplierResolution(s, "tax_id")
    name = normalize_name(inv.supplier_name)
    if name:
        s = await _by_identifier(session, org, "alias", name)
        if not s:
            s = (await session.execute(select(Supplier).where(Supplier.org_id == org))).scalars().all()
            s = next((x for x in s if normalize_name(x.name) == name or normalize_name(x.legal_name) == name), None)
        if s:
            res = SupplierResolution(s, "name")
            if tax:
                master = {i.value_normalized for i in s.identifiers if i.id_type == "tax_id"}
                if master and tax not in master:
                    res.issues.append({"code": "tax_id_mismatch", "message":
                                       f"invoice tax id {inv.supplier_tax_id} does not match supplier master"})
            return res
    return SupplierResolution(None, "none")


def verify(s: Supplier, inv: Invoice, po_currency: str | None = None) -> list[dict]:
    """Return verification failures (empty = verified for this invoice)."""
    out = []
    if s.status != "active":
        out.append({"code": "supplier_inactive", "category": "blocked_supplier", "message": f"supplier {s.code} is {s.status}"})
    if s.is_blocked:
        out.append({"code": "supplier_blocked", "category": "blocked_supplier",
                    "message": f"supplier {s.code} is blocked: {s.blocked_reason or 'no reason recorded'}"})
    if s.verification_status != "verified":
        out.append({"code": "supplier_unverified", "category": "manual_verification_required",
                    "message": f"supplier {s.code} master record is {s.verification_status}"})
    allowed = set(s.allowed_currencies or []) | {s.default_currency}
    if inv.currency and inv.currency not in allowed:
        out.append({"code": "currency_not_permitted", "category": "currency_mismatch",
                    "message": f"{inv.currency} is not permitted for supplier {s.code} (allowed: {', '.join(sorted(allowed))})"})
    if not s.beneficiary_ref:
        out.append({"code": "no_beneficiary_ref", "category": "manual_verification_required",
                    "message": "supplier has no beneficiary reference in the finance system"})
    return out
