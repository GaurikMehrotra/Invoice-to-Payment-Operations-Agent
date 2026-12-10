"""Procurement master data (suppliers, POs, goods receipts) and integrations (imports via integration_core,
credentials, webhook endpoints, simulated mailbox). Also the public signed-webhook intake endpoint."""

from __future__ import annotations

import secrets
import uuid

from fastapi import APIRouter, File, Form, Header, Request, UploadFile
from integration_core import TenantContext, tenant_scope
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select

from ..adapters.audit import audit
from ..adapters.credentials import store_credential
from ..db import system_session, tenant_session
from ..errors import Forbidden, InvalidInput, NotFound, PolicyViolation
from ..models import (
    Credential, DeadLetterRow, GoodsReceipt, IntegrationConnection, Invoice, MailboxMessage, Organization,
    PurchaseOrder, Supplier, SupplierIdentifier, SyncRun, WebhookDelivery, WebhookEndpoint,
)
from ..services import intake, matching, procurement_sync
from ..services.extraction.parsing import normalize_name, normalize_tax_id
from .common import Dep, Page, PageDep, page, requires, row

router = APIRouter(prefix="/api", tags=["procurement & integrations"])


# --- suppliers ----------------------------------------------------------------------------------------------------

@router.get("/suppliers")
async def list_suppliers(q: str | None = None, p: Page = PageDep, dep: Dep = requires("supplier.read")):
    s, ctx = dep
    cond = [Supplier.org_id == ctx.org_id]
    if q:
        cond.append(or_(Supplier.name.ilike(f"%{q}%"), Supplier.code.ilike(f"%{q}%")))
    total = (await s.execute(select(func.count()).select_from(Supplier).where(*cond))).scalar_one()
    rows = (await s.execute(select(Supplier).where(*cond).order_by(Supplier.name).limit(p.limit).offset(p.offset))).scalars()
    return page([row(x, extra={"identifiers": [row(i) for i in x.identifiers]}) for x in rows], total, p)


@router.get("/suppliers/{supplier_id}")
async def get_supplier(supplier_id: uuid.UUID, dep: Dep = requires("supplier.read")):
    s, ctx = dep
    x = (await s.execute(select(Supplier).where(Supplier.id == supplier_id, Supplier.org_id == ctx.org_id))).scalar_one_or_none()
    if not x:
        raise NotFound("supplier not found")
    pos = (await s.execute(select(PurchaseOrder).where(PurchaseOrder.supplier_id == x.id)
                           .order_by(PurchaseOrder.order_date.desc()).limit(50))).scalars().all()
    invs = (await s.execute(select(Invoice).where(Invoice.supplier_id == x.id)
                            .order_by(Invoice.received_at.desc()).limit(50))).scalars().all()
    return row(x, extra={"identifiers": [row(i) for i in x.identifiers],
                         "purchase_orders": [row(po) for po in pos],
                         "invoices": [{"id": i.id, "reference": i.reference, "state": i.state, "currency": i.currency,
                                       "grand_total": i.grand_total, "invoice_number": i.invoice_number} for i in invs]})


class SupplierIn(BaseModel):
    code: str = Field(min_length=2, max_length=40, pattern=r"^[A-Za-z0-9_.-]+$")
    name: str = Field(min_length=2, max_length=200)
    legal_name: str | None = Field(default=None, max_length=200)
    country: str | None = Field(default=None, pattern=r"^[A-Z]{2}$")
    default_currency: str = Field(pattern=r"^[A-Z]{3}$")
    allowed_currencies: list[str] = Field(default_factory=list)
    payment_terms_days: int = Field(default=30, ge=0, le=365)
    beneficiary_ref: str | None = Field(default=None, max_length=64, pattern=r"^[A-Za-z0-9_.-]+$")
    tax_id: str | None = Field(default=None, max_length=64)
    aliases: list[str] = Field(default_factory=list, max_length=20)


@router.post("/suppliers")
async def create_supplier(body: SupplierIn, dep: Dep = requires("supplier.manage")):
    """Manually created suppliers start UNVERIFIED; a different person must verify them."""
    s, ctx = dep
    x = Supplier(org_id=ctx.org_id, code=body.code, name=body.name, legal_name=body.legal_name, country=body.country,
                 default_currency=body.default_currency, allowed_currencies=body.allowed_currencies,
                 payment_terms_days=body.payment_terms_days, beneficiary_ref=body.beneficiary_ref,
                 verification_status="unverified", source_system="manual", identifiers=[])
    s.add(x)
    await s.flush()
    if body.tax_id:
        x.identifiers.append(SupplierIdentifier(org_id=ctx.org_id, id_type="tax_id", value=body.tax_id,
                                                value_normalized=normalize_tax_id(body.tax_id)))
    for a in {body.name, *body.aliases}:
        if normalize_name(a):
            x.identifiers.append(SupplierIdentifier(org_id=ctx.org_id, id_type="alias", value=a,
                                                    value_normalized=normalize_name(a)))
    await s.flush()
    await audit(s, "supplier.created", "supplier", x.id, details={"code": body.code, "created_by": str(ctx.user.id)})
    return row(x)


class SupplierStatusIn(BaseModel):
    action: str = Field(pattern=r"^(verify|reject|block|unblock|deactivate|activate)$")
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/suppliers/{supplier_id}/status")
async def supplier_status(supplier_id: uuid.UUID, body: SupplierStatusIn, dep: Dep = requires("supplier.manage")):
    s, ctx = dep
    x = (await s.execute(select(Supplier).where(Supplier.id == supplier_id, Supplier.org_id == ctx.org_id)
                         .with_for_update())).scalar_one_or_none()
    if not x:
        raise NotFound("supplier not found")
    if body.action == "verify":
        last = await _last_actor(s, x.id, "supplier.created")
        if last == str(ctx.user.id):
            raise PolicyViolation("separation of duties: the person who created a supplier cannot verify it")
        x.verification_status, x.verified_by = "verified", str(ctx.user.id)
    elif body.action == "reject":
        x.verification_status = "rejected"
    elif body.action in ("block", "unblock"):
        x.is_blocked = body.action == "block"
        x.blocked_reason = body.reason if x.is_blocked else None
    else:
        x.status = "inactive" if body.action == "deactivate" else "active"
    await audit(s, f"supplier.{body.action}", "supplier", x.id, details={"reason": body.reason})
    return row(x)


async def _last_actor(s, supplier_id: uuid.UUID, action: str) -> str | None:
    from ..models import AuditEventRow

    ev = (await s.execute(select(AuditEventRow).where(AuditEventRow.resource_id == str(supplier_id),
                                                      AuditEventRow.action == action)
                          .order_by(AuditEventRow.seq.desc()).limit(1))).scalar_one_or_none()
    return ev.actor_id if ev else None


# --- purchase orders and receipts ---------------------------------------------------------------------------------

@router.get("/purchase-orders")
async def list_pos(q: str | None = None, status: str | None = None, p: Page = PageDep,
                   dep: Dep = requires("procurement.read")):
    s, ctx = dep
    cond = [PurchaseOrder.org_id == ctx.org_id]
    if q:
        cond.append(PurchaseOrder.po_number.ilike(f"%{q}%"))
    if status:
        cond.append(PurchaseOrder.status.in_(status.split(",")))
    total = (await s.execute(select(func.count()).select_from(PurchaseOrder).where(*cond))).scalar_one()
    rows = (await s.execute(select(PurchaseOrder, Supplier.name).join(Supplier, Supplier.id == PurchaseOrder.supplier_id)
                            .where(*cond).order_by(PurchaseOrder.order_date.desc()).limit(p.limit).offset(p.offset))).all()
    return page([row(po, extra={"supplier_name": n, "line_count": len(po.lines)}) for po, n in rows], total, p)


@router.get("/purchase-orders/{po_id}")
async def get_po(po_id: uuid.UUID, dep: Dep = requires("procurement.read")):
    s, ctx = dep
    po = (await s.execute(select(PurchaseOrder).where(PurchaseOrder.id == po_id,
                                                      PurchaseOrder.org_id == ctx.org_id))).scalar_one_or_none()
    if not po:
        raise NotFound("purchase order not found")
    sup = await s.get(Supplier, po.supplier_id)
    lines = []
    for ln in po.lines:
        rec, grs = await matching.received_qty(s, ln.id)
        lines.append(row(ln, extra={"received_quantity": rec, "goods_receipts": sorted({g.gr_number for g in grs})}))
    grs = (await s.execute(select(GoodsReceipt).where(GoodsReceipt.po_id == po.id))).scalars().all()
    invs = (await s.execute(select(Invoice).where(Invoice.po_id == po.id))).scalars().all()
    return row(po, extra={"supplier": {"id": sup.id, "code": sup.code, "name": sup.name}, "lines": lines,
                          "goods_receipts": [row(g, extra={"lines": [row(x) for x in g.lines]}) for g in grs],
                          "invoices": [{"id": i.id, "reference": i.reference, "state": i.state,
                                        "grand_total": i.grand_total, "currency": i.currency} for i in invs]})


@router.get("/goods-receipts")
async def list_grs(p: Page = PageDep, dep: Dep = requires("procurement.read")):
    s, ctx = dep
    total = (await s.execute(select(func.count()).select_from(GoodsReceipt).where(GoodsReceipt.org_id == ctx.org_id))).scalar_one()
    rows = (await s.execute(select(GoodsReceipt, PurchaseOrder.po_number).join(PurchaseOrder, PurchaseOrder.id == GoodsReceipt.po_id)
                            .where(GoodsReceipt.org_id == ctx.org_id).order_by(GoodsReceipt.receipt_date.desc())
                            .limit(p.limit).offset(p.offset))).all()
    return page([row(g, extra={"po_number": n, "lines": [row(x) for x in g.lines]}) for g, n in rows], total, p)


# --- integrations -------------------------------------------------------------------------------------------------

@router.get("/integrations")
async def list_connections(dep: Dep = requires("integration.read")):
    s, ctx = dep
    cs = (await s.execute(select(IntegrationConnection).where(IntegrationConnection.org_id == ctx.org_id)
                          .order_by(IntegrationConnection.created_at))).scalars().all()
    return {"connections": [row(c) for c in cs],
            "default_mappings": procurement_sync.DEFAULT_MAPPINGS, "entities": list(procurement_sync.ENTITIES),
            "connector": procurement_sync.ProcurementTarget.spec.describe()}


class ConnectionIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    config: dict = Field(default_factory=dict)
    mapping: dict | None = None


@router.post("/integrations")
async def create_connection(body: ConnectionIn, dep: Dep = requires("integration.manage")):
    s, ctx = dep
    if set(body.config) - {"delimiter", "encoding"}:
        raise InvalidInput("config may only contain delimiter and encoding (secrets belong in Credentials)")
    if body.mapping:
        from integration_core.mapping import MappingSpec

        for ent, spec in body.mapping.items():
            if ent not in procurement_sync.ENTITIES:
                raise InvalidInput(f"unknown entity {ent}")
            MappingSpec.model_validate(spec)
    c = IntegrationConnection(org_id=ctx.org_id, name=body.name, purpose="procurement", connector_type="csv",
                              config=body.config, mapping=body.mapping)
    s.add(c)
    await s.flush()
    await audit(s, "integration.created", "integration_connection", c.id, details={"name": body.name})
    return row(c)


@router.post("/integrations/{connection_id}/import")
async def run_import(connection_id: uuid.UUID, entity: str = Form(...), file: UploadFile = File(...),
                     dep: Dep = requires("integration.manage")):
    s, ctx = dep
    conn = await procurement_sync.get_connection(s, ctx.org_id, connection_id)
    data = await file.read(10 * 1024 * 1024 + 1)
    if len(data) > 10 * 1024 * 1024:
        raise InvalidInput("file too large (10 MB max)")
    key = procurement_sync.put_export(ctx.org_id, data)
    run = await procurement_sync.run_import(s, conn, entity, key, str(ctx.user.id))
    return row(run)


@router.get("/integrations/sync-runs")
async def sync_runs(p: Page = PageDep, dep: Dep = requires("integration.read")):
    s, ctx = dep
    total = (await s.execute(select(func.count()).select_from(SyncRun).where(SyncRun.org_id == ctx.org_id))).scalar_one()
    rows = (await s.execute(select(SyncRun).where(SyncRun.org_id == ctx.org_id).order_by(SyncRun.started_at.desc())
                            .limit(p.limit).offset(p.offset))).scalars()
    return page([row(r) for r in rows], total, p)


@router.get("/integrations/dead-letters")
async def dead_letters(dep: Dep = requires("integration.read")):
    s, ctx = dep
    rows = (await s.execute(select(DeadLetterRow).where(DeadLetterRow.org_id == ctx.org_id)
                            .order_by(DeadLetterRow.created_at.desc()).limit(200))).scalars()
    return [row(r) for r in rows]


# --- credentials (secrets are write-only) -------------------------------------------------------------------------

@router.get("/credentials")
async def list_credentials(dep: Dep = requires("integration.read")):
    s, ctx = dep
    rows = (await s.execute(select(Credential).where(Credential.org_id == ctx.org_id))).scalars()
    return [row(c, exclude={"ciphertext"}) for c in rows]


class CredentialIn(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    secret: dict  # integration_core credential shape, e.g. {"kind": "api_key", "api_key": "..."}


@router.post("/credentials")
async def create_credential(body: CredentialIn, dep: Dep = requires("credential.manage")):
    s, ctx = dep
    try:
        c = await store_credential(s, ctx.org_id, body.name, body.secret, str(ctx.user.id))
    except ValueError as e:
        raise InvalidInput(f"invalid credential: {str(e)[:200]}") from None
    await audit(s, "credential.created", "credential", c.id, details={"name": body.name, "kind": c.kind,
                                                                     "fingerprint": c.fingerprint})
    return row(c, exclude={"ciphertext"})


@router.put("/credentials/{credential_id}")
async def rotate_credential(credential_id: uuid.UUID, body: CredentialIn, dep: Dep = requires("credential.manage")):
    s, ctx = dep
    c = (await s.execute(select(Credential).where(Credential.id == credential_id,
                                                  Credential.org_id == ctx.org_id))).scalar_one_or_none()
    if not c:
        raise NotFound("credential not found")
    try:
        await store_credential(s, ctx.org_id, c.name, body.secret, str(ctx.user.id), existing=c)
    except ValueError as e:
        raise InvalidInput(f"invalid credential: {str(e)[:200]}") from None
    await audit(s, "credential.rotated", "credential", c.id, details={"fingerprint": c.fingerprint})
    return row(c, exclude={"ciphertext"})


# --- intake channels ----------------------------------------------------------------------------------------------

@router.get("/intake/webhooks")
async def list_webhooks(dep: Dep = requires("integration.read")):
    s, ctx = dep
    eps = (await s.execute(select(WebhookEndpoint).where(WebhookEndpoint.org_id == ctx.org_id))).scalars().all()
    dels = (await s.execute(select(WebhookDelivery).where(WebhookDelivery.org_id == ctx.org_id)
                            .order_by(WebhookDelivery.received_at.desc()).limit(100))).scalars().all()
    return {"endpoints": [row(e, extra={"url": f"/api/public/webhooks/{ctx.org_id}/{e.id}"}) for e in eps],
            "deliveries": [row(d) for d in dels]}


class WebhookIn(BaseModel):
    name: str = Field(min_length=2, max_length=120, pattern=r"^[A-Za-z0-9_.-]+$")
    tolerance_seconds: int = Field(default=300, ge=30, le=3600)


@router.post("/intake/webhooks")
async def create_webhook(body: WebhookIn, dep: Dep = requires("intake.configure")):
    s, ctx = dep
    secret = secrets.token_urlsafe(32)
    cred = await store_credential(s, ctx.org_id, f"Webhook {body.name} signing secret",
                                  {"kind": "hmac_secret", "secret": secret}, str(ctx.user.id))
    ep = WebhookEndpoint(org_id=ctx.org_id, name=body.name, credential_id=cred.id, tolerance_seconds=body.tolerance_seconds)
    s.add(ep)
    await s.flush()
    await audit(s, "webhook.created", "webhook_endpoint", ep.id, details={"name": body.name})
    return {"endpoint": row(ep), "url": f"/api/public/webhooks/{ctx.org_id}/{ep.id}", "signing_secret": secret,
            "signature_header": "X-EIP-Signature", "note": "The signing secret is shown once."}


@router.get("/intake/mailbox")
async def mailbox(dep: Dep = requires("invoice.read")):
    s, ctx = dep
    msgs = (await s.execute(select(MailboxMessage).where(MailboxMessage.org_id == ctx.org_id)
                            .order_by(MailboxMessage.received_at.desc()).limit(100))).scalars().all()
    return {"address": f"ap@{ctx.org.slug}.invoices.local", "simulated": True, "messages": [row(m) for m in msgs]}


@router.post("/intake/mailbox/simulate")
async def simulate_email(sender: str = Form(..., max_length=320), subject: str = Form("Invoice", max_length=300),
                         files: list[UploadFile] = File(...), dep: Dep = requires("invoice.upload")):
    """SIMULATED MAILBOX: drops an RFC 822 message into the tenant's local inbox folder, then polls it."""
    s, ctx = dep
    atts = [(f.filename or "attachment", await f.read(15 * 1024 * 1024), f.content_type or "application/octet-stream")
            for f in files[:10]]
    intake.drop_message(ctx.org, sender, subject, atts)
    stats = await intake.poll_mailbox(s, ctx.org)
    return {"simulated": True, **stats}


# --- public webhook intake (no session auth: HMAC signature + replay guard) -----------------------------------------

public = APIRouter(prefix="/api/public", tags=["public intake"])


@public.post("/webhooks/{org_id}/{endpoint_id}")
async def webhook_intake(org_id: uuid.UUID, endpoint_id: uuid.UUID, request: Request,
                         x_eip_signature: str | None = Header(default=None)):
    body = await request.body()
    async with system_session() as sys:
        if not await sys.get(Organization, org_id):
            raise NotFound("webhook endpoint not found")
    with tenant_scope(TenantContext(tenant_id=str(org_id), actor_id=f"webhook:{endpoint_id}", actor_type="system")):
        try:
            async with tenant_session(org_id) as s:
                return await intake.receive_webhook(s, org_id, endpoint_id, body, x_eip_signature)
        except Forbidden as e:  # the failed transaction rolled back; record the rejection durably
            async with tenant_session(org_id) as s:
                await audit(s, "webhook.rejected", "webhook_endpoint", endpoint_id, outcome="denied",
                            details={"reason": e.message[:200]})
            raise
