"""Extraction pipeline: original document → normalized pages (PDF text / OCR) → schema-constrained model extraction
(or the labelled demo provider) → Pydantic validation → evidence verification → persisted run, fields and version."""

from __future__ import annotations

import time
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import delete
from sqlalchemy.ext.asyncio import AsyncSession

from ...adapters.audit import audit
from ...models import DocumentPage, ExtractedField, ExtractionRun, Invoice
from .. import invoices as inv_svc
from ..ai.base import StructuredRequest
from ..ai.gateway import run_structured
from ..ai.prompts import EXTRACTION_SYSTEM
from ..storage import read_original
from .document import NormalizedDocument, normalize_document
from .evidence import UNVERIFIED_CONFIDENCE_CAP, verify
from .rules import extract_with_rules
from .schemas import HEADER_FIELDS, LINE_FIELDS, InvoiceExtraction
from .text_screen import find_injection_phrases

REVIEW_THRESHOLD = 0.75
MIN_READABLE_CHARS = 40


@dataclass
class ExtractionOutcome:
    run: ExtractionRun
    readable: bool
    low_confidence_fields: list[str]
    unverified_fields: list[str]
    missing_required: list[str]
    injection_phrases: list[str]
    mean_confidence: float
    doc: NormalizedDocument


def build_user_prompt(doc: NormalizedDocument) -> str:
    return ("Extract the invoice fields from this document.\n\n<untrusted_document>\n" + doc.tagged_text()
            + "\n</untrusted_document>")


async def persist_pages(session: AsyncSession, inv: Invoice, doc: NormalizedDocument) -> None:
    await session.execute(delete(DocumentPage).where(DocumentPage.document_id == inv.document_id))
    for p in doc.pages:
        session.add(DocumentPage(
            org_id=inv.org_id, document_id=inv.document_id, page_no=p.page_no, width=p.width, height=p.height,
            text_method=p.method, ocr_confidence=p.ocr_confidence, text=p.text,
            words=[[w.text, round(w.x0, 2), round(w.top, 2), round(w.x1, 2), round(w.bottom, 2), round(w.conf, 3)]
                   for w in p.words],
            lines=[[ln.text, *[round(c, 2) for c in ln.bbox], round(ln.conf, 3)] for ln in p.lines]))


async def run_extraction(session: AsyncSession, inv: Invoice, actor: str) -> ExtractionOutcome:
    t0 = time.perf_counter()
    document = await inv_svc.document_for(session, inv)
    data = read_original(inv.org_id, document.storage_key, document.sha256)
    doc = normalize_document(data, document.detected_mime)
    document.page_count = len(doc.pages)
    await persist_pages(session, inv, doc)
    readable = doc.char_count >= MIN_READABLE_CHARS

    req = StructuredRequest(task="extraction", system=EXTRACTION_SYSTEM, user=build_user_prompt(doc),
                            schema=InvoiceExtraction, max_tokens=16000)
    if readable:
        result = await run_structured(inv.org_id, req, invoice_id=inv.id, demo=lambda: extract_with_rules(doc))
    else:
        result = None
    run = ExtractionRun(org_id=inv.org_id, invoice_id=inv.id, document_id=document.id,
                        status="succeeded" if result and result.output else "failed",
                        provider=result.provider if result else "none", model=result.model if result else None,
                        mode=result.mode if result else "none", text_methods=doc.methods, page_count=len(doc.pages),
                        raw_output=result.output.model_dump(mode="json") if result and result.output else None,
                        error=None if readable and result and result.output else
                        (result.error if result else "document has no machine-readable text (OCR found none)"))
    session.add(run)
    await session.flush()
    injection = find_injection_phrases("\n".join(p.text for p in doc.pages))
    if not run.raw_output:
        run.duration_ms = (time.perf_counter() - t0) * 1000
        run.finished_at = datetime.now(UTC)
        return ExtractionOutcome(run, readable, [], [], [], injection, 0.0, doc)

    ext: InvoiceExtraction = result.output  # type: ignore[assignment]
    method_base = "+".join(doc.methods) + ("+model" if result.mode == "live_model" else "+demo_rules")
    low, unverified, confs = [], [], []
    header_vals: dict[str, str | None] = {}

    def record(path: str, field: str, ev) -> str | None:
        ok, src, page_no, bbox = verify(doc, field, ev)
        conf = ev.confidence if ok else min(ev.confidence, UNVERIFIED_CONFIDENCE_CAP)
        needs = (ev.value is not None) and (conf < REVIEW_THRESHOLD or not ok)
        if ev.value is not None:
            confs.append(conf)
            if not ok:
                unverified.append(path)
            if conf < REVIEW_THRESHOLD:
                low.append(path)
        session.add(ExtractedField(
            org_id=inv.org_id, run_id=run.id, invoice_id=inv.id, field_path=path, value=ev.value,
            confidence=round(conf, 3), is_missing=ev.value is None, page_no=page_no, bbox=bbox, source_text=src,
            evidence_ref=f"doc:{document.id}:p{page_no}:l{ev.evidence.split(':l')[1]}" if ok and page_no else None,
            evidence_verified=ok, method=method_base, needs_review=needs))
        return ev.value

    for f in HEADER_FIELDS:
        header_vals[f] = record(f"header.{f}", f, getattr(ext.header, f))
    line_vals = []
    for i, ln in enumerate(ext.lines):
        line_vals.append({f: record(f"lines[{i}].{f}", f, getattr(ln, f)) for f in LINE_FIELDS})

    inv_svc.apply_values(inv, header_vals, line_vals)
    inv.extraction_confidence = round(sum(confs) / len(confs), 3) if confs else 0.0
    await inv_svc.new_version(session, inv, "extraction", actor)
    run.evidence_check = {"verified": len(confs) - len(unverified), "unverified": unverified[:50],
                          "low_confidence": low[:50], "model_flagged_injection": ext.suspicious_instructions_detected}
    run.duration_ms = (time.perf_counter() - t0) * 1000
    run.finished_at = datetime.now(UTC)
    missing = [f for f in ("supplier_name", "invoice_number", "invoice_date", "currency", "grand_total")
               if not header_vals.get(f)]
    await audit(session, "invoice.extracted", "invoice", inv.id, invoice_id=inv.id, actor_id=actor, actor_type="worker",
                details={"run_id": str(run.id), "provider": run.provider, "mode": run.mode, "model": run.model,
                         "methods": doc.methods, "pages": len(doc.pages), "fields_unverified": len(unverified),
                         "low_confidence": len(low)})
    return ExtractionOutcome(run, readable, low, unverified, missing, injection, inv.extraction_confidence or 0.0, doc)
