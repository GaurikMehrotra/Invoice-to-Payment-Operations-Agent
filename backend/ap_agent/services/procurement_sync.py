"""Procurement master data (suppliers, purchase orders, goods receipts) imported through Project 1's integration core.

Source: integration_core's `CsvSourceConnector` reading an uploaded export from the tenant object store (or any other
registered source connector). Pipeline: integration_core `RecordProcessor` (mapping → validation → idempotency claim →
lookup → conflict policy → upsert with retry) with Project 2's durable stores. Target: `ProcurementTarget`, a Project 2
TargetConnector that writes to the procurement tables. Reconciliation uses integration_core's `ReconciliationLedger`.

Supplier records imported from a configured master-data connection are marked `verified` only when the source row
says so (the ERP is the system of record); nothing is verified because an AI model recognised a name.
"""

from __future__ import annotations

import io
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from integration_core import TenantContext, content_hash
from integration_core.storage import LocalObjectStore
from integration_core.connectors import (
    Capability, ConnectorKind, ConnectorRuntime, ConnectorSpec, HealthReport, HealthStatus, TargetConnector,
    TargetRecord, WriteResult,
)
from integration_core.connectors.builtin import CsvSourceConfig, CsvSourceConnector
from integration_core.errors import PermanentError
from integration_core.mapping import MappingSpec
from integration_core.sync import (
    ConflictPolicy, DeadLetter, PipelineConfig, ReconciliationLedger, RecordProcessor, RecordState, RetryPolicy,
)
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from ..adapters.audit import audit
from ..adapters.metrics import metrics
from ..adapters.stores import DbDeadLetterSink, DbIdempotencyStore, DbRecordStateStore
from ..config import get_settings
from ..errors import InvalidInput, NotFound
from ..models import (
    GoodsReceipt, GRLine, IntegrationConnection, POLine, PurchaseOrder, Supplier, SupplierIdentifier, SyncRun,
)
from .extraction.parsing import normalize_name, normalize_tax_id

ENTITIES = ("supplier", "po_line", "gr_line")


def _f(target: str, source: str, type_: str = "string", required: bool = False) -> dict:
    return {"target": target, "source": source, "type": type_, "required": required}


# Default mappings for the documented CSV export formats (editable per connection).
DEFAULT_MAPPINGS: dict[str, dict] = {
    "supplier": {"source_entity": "records", "target_entity": "supplier", "key_field": "code", "id_source": "supplier_code",
                 "fields": [_f("code", "supplier_code", required=True), _f("name", "name", required=True),
                            _f("legal_name", "legal_name"), _f("country", "country"), _f("tax_id", "tax_id"),
                            _f("status", "status"), _f("blocked", "blocked"), _f("verified", "verified"),
                            _f("default_currency", "currency", required=True),
                            _f("allowed_currencies", "allowed_currencies"), _f("payment_terms_days", "payment_terms_days"),
                            _f("beneficiary_ref", "beneficiary_ref"), _f("aliases", "aliases")]},
    "po_line": {"source_entity": "records", "target_entity": "po_line", "key_field": "key", "id_source": "line_key",
                "fields": [_f("key", "line_key", required=True), _f("po_number", "po_number", required=True),
                           _f("supplier_code", "supplier_code", required=True), _f("currency", "currency", required=True),
                           _f("order_date", "order_date", required=True), _f("po_status", "po_status"),
                           _f("bill_to_entity", "bill_to_entity"), _f("buyer", "buyer"),
                           _f("line_no", "line_no", required=True), _f("sku", "sku"),
                           _f("description", "description", required=True), _f("quantity", "quantity", required=True),
                           _f("unit", "unit"), _f("unit_price", "unit_price", required=True), _f("tax_rate", "tax_rate")]},
    "gr_line": {"source_entity": "records", "target_entity": "gr_line", "key_field": "key", "id_source": "line_key",
                "fields": [_f("key", "line_key", required=True), _f("gr_number", "gr_number", required=True),
                           _f("po_number", "po_number", required=True), _f("po_line_no", "po_line_no", required=True),
                           _f("receipt_date", "receipt_date", required=True),
                           _f("quantity_received", "quantity_received", required=True),
                           _f("quantity_returned", "quantity_returned"), _f("status", "status"),
                           _f("received_by", "received_by")]},
}


def _dec(v: Any, field: str) -> Decimal:
    try:
        return Decimal(str(v).strip())
    except (InvalidOperation, ValueError):
        raise PermanentError(f"{field}: not a decimal number") from None


def _date(v: Any, field: str) -> date:
    try:
        return date.fromisoformat(str(v).strip())
    except ValueError:
        raise PermanentError(f"{field}: expected YYYY-MM-DD") from None


def _bool(v: Any) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "y")


class ProcurementTargetConfig(BaseModel):
    source_system: str = "erp_export"


class ProcurementTarget(TargetConnector):
    """Project 2 target connector writing procurement master data into this application's tables (tenant-scoped)."""

    spec: ClassVar[ConnectorSpec] = ConnectorSpec(
        type="ap_procurement_store", display_name="AP procurement store", kind=ConnectorKind.TARGET,
        config_model=ProcurementTargetConfig,
        capabilities=frozenset({Capability.WRITE, Capability.UPSERT, Capability.LOOKUP}),
        description="Suppliers, purchase orders and goods receipts used for matching.")

    def __init__(self, config: BaseModel | dict[str, Any], runtime: ConnectorRuntime, *, session: AsyncSession):
        super().__init__(config, runtime)
        self.session = session
        self.org_id = uuid.UUID(runtime.tenant.tenant_id)

    async def health_check(self) -> HealthReport:
        return HealthReport(status=HealthStatus.HEALTHY, message="database target")

    async def _supplier(self, code: str) -> Supplier | None:
        return (await self.session.execute(select(Supplier).where(Supplier.org_id == self.org_id,
                                                                  Supplier.code == code))).scalar_one_or_none()

    async def _po(self, po_number: str) -> PurchaseOrder | None:
        return (await self.session.execute(select(PurchaseOrder).where(
            PurchaseOrder.org_id == self.org_id, PurchaseOrder.po_number == po_number))).scalar_one_or_none()

    async def get(self, entity: str, key: str) -> TargetRecord | None:
        if entity == "supplier":
            s = await self._supplier(key)
            if not s:
                return None
            tax = next((i.value for i in s.identifiers if i.id_type == "tax_id"), None)
            return TargetRecord(key=key, updated_at=s.updated_at, data={
                "code": s.code, "name": s.name, "legal_name": s.legal_name, "country": s.country, "tax_id": tax,
                "default_currency": s.default_currency, "beneficiary_ref": s.beneficiary_ref})
        if entity == "po_line":
            po_number, _, line_no = key.rpartition(":")
            po = await self._po(po_number)
            ln = next((x for x in po.lines if str(x.line_no) == line_no), None) if po else None
            return TargetRecord(key=key, updated_at=po.updated_at, data={
                "po_number": po.po_number, "line_no": str(ln.line_no), "description": ln.description,
                "quantity": str(ln.quantity), "unit_price": str(ln.unit_price)}) if ln else None
        if entity == "gr_line":
            gr_number = key.split(":", 1)[0]
            gr = (await self.session.execute(select(GoodsReceipt).where(
                GoodsReceipt.org_id == self.org_id, GoodsReceipt.gr_number == gr_number))).scalar_one_or_none()
            return TargetRecord(key=key, data={"gr_number": gr.gr_number}, updated_at=gr.created_at) if gr else None
        raise PermanentError(f"unsupported entity {entity}")

    async def upsert(self, entity: str, key: str, payload: dict[str, Any], *,
                     idempotency_key: str | None = None) -> WriteResult:
        src = self.config.source_system
        if entity == "supplier":
            s = await self._supplier(key)
            created = s is None
            if created:
                s = Supplier(org_id=self.org_id, code=key, name=payload["name"], default_currency=payload["default_currency"])
                self.session.add(s)
            s.name, s.legal_name = payload["name"], payload.get("legal_name") or None
            s.country = (payload.get("country") or "")[:2].upper() or None
            s.default_currency = payload["default_currency"].upper()
            s.allowed_currencies = [c.strip().upper() for c in (payload.get("allowed_currencies") or "").split("|") if c.strip()]
            s.payment_terms_days = int(payload.get("payment_terms_days") or 30)
            s.beneficiary_ref = payload.get("beneficiary_ref") or None
            s.status = (payload.get("status") or "active").lower()
            s.is_blocked = _bool(payload.get("blocked"))
            s.verification_status = "verified" if _bool(payload.get("verified")) else "unverified"
            s.verified_by = f"master_data:{src}" if s.verification_status == "verified" else None
            s.source_system, s.external_id, s.content_hash = src, key, content_hash(payload)
            await self.session.flush()
            await self.session.refresh(s, ["identifiers"])
            wanted = set()
            if payload.get("tax_id"):
                wanted.add(("tax_id", payload["tax_id"], normalize_tax_id(payload["tax_id"])))
            for a in (payload.get("aliases") or "").split("|"):
                if a.strip():
                    wanted.add(("alias", a.strip(), normalize_name(a.strip())))
            wanted.add(("alias", s.name, normalize_name(s.name)))
            have = {(i.id_type, i.value_normalized): i for i in s.identifiers}
            for t, v, n in wanted:
                if n and (t, n) not in have:
                    s.identifiers.append(SupplierIdentifier(org_id=self.org_id, id_type=t, value=v, value_normalized=n))
            for (t, n), i in have.items():
                if t == "tax_id" and (t, n) not in {(w[0], w[2]) for w in wanted}:
                    s.identifiers.remove(i)
            await self.session.flush()
            return WriteResult(key=key, operation="created" if created else "updated", target_id=str(s.id))

        if entity == "po_line":
            sup = await self._supplier(payload["supplier_code"])
            if not sup:
                raise PermanentError(f"unknown supplier {payload['supplier_code']}")
            po = await self._po(payload["po_number"])
            if not po:
                po = PurchaseOrder(org_id=self.org_id, po_number=payload["po_number"], supplier_id=sup.id,
                                   currency=payload["currency"].upper(), order_date=_date(payload["order_date"], "order_date"),
                                   source_system=src)
                self.session.add(po)
                await self.session.flush()
                await self.session.refresh(po, ["lines"])
            po.supplier_id, po.currency = sup.id, payload["currency"].upper()
            po.status = (payload.get("po_status") or po.status or "open").lower()
            po.bill_to_entity, po.buyer = payload.get("bill_to_entity") or po.bill_to_entity, payload.get("buyer") or po.buyer
            line_no = int(payload["line_no"])
            ln = next((x for x in po.lines if x.line_no == line_no), None)
            created = ln is None
            if created:
                ln = POLine(org_id=self.org_id, line_no=line_no, description=payload["description"],
                            quantity=_dec(payload["quantity"], "quantity"), unit_price=_dec(payload["unit_price"], "unit_price"))
                po.lines.append(ln)
            ln.sku, ln.description = payload.get("sku") or None, payload["description"]
            ln.quantity, ln.unit_price = _dec(payload["quantity"], "quantity"), _dec(payload["unit_price"], "unit_price")
            ln.unit = payload.get("unit") or "EA"
            ln.tax_rate = _dec(payload.get("tax_rate") or "0", "tax_rate")
            await self.session.flush()
            po.total_amount = sum((x.quantity * x.unit_price for x in po.lines), Decimal(0))
            return WriteResult(key=key, operation="created" if created else "updated", target_id=str(ln.id))

        if entity == "gr_line":
            po = await self._po(payload["po_number"])
            if not po:
                raise PermanentError(f"unknown purchase order {payload['po_number']}")
            pol = next((x for x in po.lines if x.line_no == int(payload["po_line_no"])), None)
            if not pol:
                raise PermanentError(f"PO {po.po_number} has no line {payload['po_line_no']}")
            gr = (await self.session.execute(select(GoodsReceipt).where(
                GoodsReceipt.org_id == self.org_id, GoodsReceipt.gr_number == payload["gr_number"]))).scalar_one_or_none()
            if not gr:
                gr = GoodsReceipt(org_id=self.org_id, gr_number=payload["gr_number"], po_id=po.id,
                                  receipt_date=_date(payload["receipt_date"], "receipt_date"))
                self.session.add(gr)
                await self.session.flush()
                await self.session.refresh(gr, ["lines"])
            elif gr.po_id != po.id:
                raise PermanentError(f"goods receipt {gr.gr_number} belongs to another PO")
            gr.status = (payload.get("status") or "posted").lower()
            gr.received_by = payload.get("received_by") or gr.received_by
            gl = next((x for x in gr.lines if x.po_line_id == pol.id), None)
            created = gl is None
            if created:
                gl = GRLine(org_id=self.org_id, po_line_id=pol.id, quantity_received=Decimal(0))
                gr.lines.append(gl)
            gl.quantity_received = _dec(payload["quantity_received"], "quantity_received")
            gl.quantity_returned = _dec(payload.get("quantity_returned") or "0", "quantity_returned")
            await self.session.flush()
            return WriteResult(key=key, operation="created" if created else "updated", target_id=str(gl.id))
        raise PermanentError(f"unsupported entity {entity}")


def object_store() -> LocalObjectStore:
    return LocalObjectStore(get_settings().storage_root)


def put_export(org_id: uuid.UUID, data: bytes) -> str:
    key, _, _ = object_store().put(str(org_id), io.BytesIO(data), suffix=".csv", max_bytes=10 * 1024 * 1024)
    return key


async def run_import(session: AsyncSession, conn: IntegrationConnection, entity: str, file_key: str,
                     actor_id: str) -> SyncRun:
    """Run one import through the shared integration core pipeline. All writes share this transaction."""
    if entity not in ENTITIES:
        raise InvalidInput(f"entity must be one of {ENTITIES}")
    if not conn.enabled:
        raise InvalidInput("connection is disabled")
    org_id = conn.org_id
    tenant = TenantContext(tenant_id=str(org_id), actor_id=actor_id, actor_type="connector")
    runtime = ConnectorRuntime(tenant=tenant, connector_id=str(conn.id), object_store=object_store(), metrics=metrics)
    mapping = MappingSpec.model_validate((conn.mapping or {}).get(entity) or DEFAULT_MAPPINGS[entity])
    src_cfg = CsvSourceConfig(file_key=file_key, id_column=mapping.id_source,
                              **{k: v for k, v in (conn.config or {}).items() if k in ("delimiter", "encoding")})
    source = CsvSourceConnector(src_cfg, runtime)
    target = ProcurementTarget({"source_system": conn.name[:40]}, runtime, session=session)
    cfg = PipelineConfig(tenant_id=str(org_id), source_connector_id=str(conn.id), source_system=conn.connector_type,
                         target_connector_id=f"ap_procurement_store:{org_id}", target_entity=entity, mapping=mapping,
                         conflict_policy=ConflictPolicy.SOURCE_WINS, retry=RetryPolicy(max_attempts=2, base_delay=0.1))
    state = DbRecordStateStore(session, org_id, conn.id, entity)
    proc = RecordProcessor(cfg, target=target, idempotency=DbIdempotencyStore(session, org_id), state=state,
                           metrics=metrics)
    run = SyncRun(org_id=org_id, connection_id=conn.id, entity=entity, status="running", stats={})
    session.add(run)
    await session.flush()
    ledger = ReconciliationLedger(scope=f"{conn.id}:{entity}:{run.id}")
    stats: dict[str, int] = {}
    issues: list[dict] = []
    async with source:
        async for page in source.fetch("records", None, 500):
            for raw in page.records:
                async with session.begin_nested():
                    out = await proc.process(raw)
                stats[out.status] = stats.get(out.status, 0) + 1
                ledger.record(raw.external_id, out.status)
                if out.succeeded and out.written_payload is not None and out.content_hash:
                    await state.put(raw.external_id, RecordState(target_key=out.target_key or "",
                                                                 content_hash=out.content_hash,
                                                                 baseline=out.written_payload,
                                                                 source_updated_at=raw.updated_at))
                    actual = await target.get(entity, out.target_key or "")
                    ledger.verify_target(raw.external_id, out.content_hash, actual.data if actual else None,
                                         out.content_hash if actual else None)
                elif out.status in ("quarantined", "dead_lettered", "conflict") and out.error:
                    issues.append({"external_id": raw.external_id, "status": out.status,
                                   "message": out.error.message, "path": out.error.path})
                    if out.status == "dead_lettered":
                        await DbDeadLetterSink(session, {"raw": raw.data}).put(DeadLetter(
                            tenant_id=str(org_id), job_id=str(run.id), record_ref=raw.source_ref,
                            external_id=raw.external_id, error=out.error, attempts=out.attempts,
                            replay_eligible=False))
    report = ledger.finish()
    run.stats = {**stats, "issues": issues[:200]}
    run.reconciliation = report.model_dump(mode="json")
    run.status = "succeeded" if not issues else "completed_with_issues"
    run.finished_at = datetime.now(UTC)
    conn.last_sync_at, conn.last_sync_status = run.finished_at, run.status
    await audit(session, "integration.import_completed", "integration_connection", conn.id, actor_id=actor_id,
                actor_type="user", details={"entity": entity, "stats": stats, "issues": len(issues),
                                            "balanced": report.balanced})
    return run


async def get_connection(session: AsyncSession, org_id: uuid.UUID, conn_id: uuid.UUID) -> IntegrationConnection:
    c = (await session.execute(select(IntegrationConnection).where(
        IntegrationConnection.id == conn_id, IntegrationConnection.org_id == org_id))).scalar_one_or_none()
    if not c:
        raise NotFound("connection not found")
    return c
