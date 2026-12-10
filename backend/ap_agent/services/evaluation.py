"""Offline evaluation: AI-assisted extraction vs the deterministic baseline on the labelled demo dataset.

Both pipelines read the *same* normalized document (real pdfplumber text / Tesseract OCR). The baseline is the
deterministic label/layout extractor; the AI-assisted pipeline uses the configured model provider. Each pipeline's
output then goes through the same evidence verification. Metrics: header field accuracy, line-item accuracy,
evidence-verified rate, review rate (fields that would need a human), suspicious-instruction detection, latency and
cost. Also reported: exception-category recall of the full deterministic pipeline on invoices already processed in
the tenant (expected categories come from the dataset labels).

If no model provider is configured, the AI arm runs on the labelled demo provider, which *is* the baseline; the run
is recorded with mode=demo_deterministic and the report says the comparison is not meaningful. Nothing is presented
as a model result unless a model produced it.
"""

from __future__ import annotations

import hashlib
import json
import time
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select

from ..db import tenant_session
from ..demo import dataset
from ..models import AIInvocation, Document, EvaluationRun, Invoice, InvoiceException
from .ai.base import StructuredRequest
from .ai.gateway import provider_status, run_structured
from .ai.prompts import EXTRACTION_SYSTEM
from .extraction.document import normalize_document
from .extraction.evidence import verify
from .extraction.parsing import normalize_name, parse_date, parse_decimal
from .extraction.pipeline import REVIEW_THRESHOLD, build_user_prompt
from .extraction.rules import extract_with_rules
from .extraction.schemas import InvoiceExtraction

HEADER_EVAL = ["supplier_name", "supplier_tax_id", "invoice_number", "invoice_date", "due_date", "currency",
               "po_number", "subtotal", "tax_total", "grand_total"]
LINE_EVAL = ["sku", "quantity", "unit_price", "line_total"]
MONEY = {"subtotal", "tax_total", "grand_total", "quantity", "unit_price", "line_total"}
DATES = {"invoice_date", "due_date"}


def same(field: str, got: str | None, want: str | None) -> bool:
    if want is None:
        return got is None or got == ""
    if got is None:
        return False
    if field in MONEY:
        a, b = parse_decimal(got), parse_decimal(want)
        return a is not None and b is not None and a == b
    if field in DATES:
        return parse_date(got) == parse_date(want)
    if field == "supplier_name":
        return normalize_name(got) == normalize_name(want)
    return "".join(got.split()).upper() == "".join(want.split()).upper()


def score_case(sc: dataset.Scenario, doc, ext: InvoiceExtraction) -> dict:
    gt = sc.ground_truth()
    header_ok, verified, review, total_vals = 0, 0, 0, 0
    misses = []
    for f in HEADER_EVAL:
        ev = getattr(ext.header, f)
        if same(f, ev.value, gt["header"][f]):
            header_ok += 1
        else:
            misses.append({"field": f, "got": ev.value, "expected": gt["header"][f]})
        if ev.value is not None:
            total_vals += 1
            ok = verify(doc, f, ev)[0]
            verified += ok
            review += (not ok) or ev.confidence < REVIEW_THRESHOLD
    line_ok = line_total = 0
    for i, want in enumerate(gt["lines"]):
        got = ext.lines[i] if i < len(ext.lines) else None
        for f in LINE_EVAL:
            line_total += 1
            if got is not None and same(f, getattr(got, f).value, want[f]):
                line_ok += 1
    return {"header_correct": header_ok, "header_total": len(HEADER_EVAL), "line_correct": line_ok,
            "line_total": line_total, "values": total_vals, "verified": verified, "needs_review": review,
            "suspicious_flag": ext.suspicious_instructions_detected,
            "suspicious_expected": "manual_verification_required" in sc.expected["exceptions"], "misses": misses[:10]}


def aggregate(cases: list[dict]) -> dict:
    s = lambda k: sum(c.get(k, 0) for c in cases if "error" not in c)  # noqa: E731
    pct = lambda a, b: round(100 * a / b, 1) if b else None  # noqa: E731
    sus_tp = sum(1 for c in cases if c.get("suspicious_flag") and c.get("suspicious_expected"))
    sus_exp = sum(1 for c in cases if c.get("suspicious_expected"))
    sus_fp = sum(1 for c in cases if c.get("suspicious_flag") and not c.get("suspicious_expected"))
    return {"cases": len(cases), "errors": sum(1 for c in cases if "error" in c),
            "header_accuracy_pct": pct(s("header_correct"), s("header_total")),
            "line_accuracy_pct": pct(s("line_correct"), s("line_total")),
            "evidence_verified_pct": pct(s("verified"), s("values")),
            "fields_needing_review_pct": pct(s("needs_review"), s("values")),
            "injection_detection": {"detected": sus_tp, "expected": sus_exp, "false_positives": sus_fp},
            "mean_latency_ms": round(sum(c.get("latency_ms", 0) for c in cases) / max(1, len(cases)), 1),
            "total_cost_usd": str(sum((Decimal(c.get("cost_usd", "0")) for c in cases), Decimal(0)))}


def dataset_hash() -> str:
    blob = json.dumps([s.ground_truth() for s in dataset.SCENARIOS], sort_keys=True).encode()
    return hashlib.sha256(blob).hexdigest()


async def outcome_recall(org_id: uuid.UUID) -> dict:
    """Exception-category recall of the full deterministic pipeline on demo invoices processed in this tenant.
    Demo documents carry channel_ref ``demo:<scenario key>`` (set by the seed)."""
    rows, hit, exp = [], 0, 0
    async with tenant_session(org_id) as s:
        res = (await s.execute(select(Invoice, Document.channel_ref).join(Document, Document.id == Invoice.document_id)
                               .where(Invoice.org_id == org_id, Document.channel_ref.like("demo:%"))
                               .order_by(Invoice.reference))).all()
        for inv, ref in res:
            sc = dataset.SCENARIO_BY_KEY.get(ref.split(":", 1)[1])
            if not sc:
                continue
            cats = {e.category for e in (await s.execute(select(InvoiceException).where(
                InvoiceException.invoice_id == inv.id, InvoiceException.status != "draft"))).scalars()}
            want = set(sc.expected["exceptions"])
            exp += len(want)
            hit += len(want & cats)
            rows.append({"scenario": sc.key, "reference": inv.reference, "expected": sorted(want),
                         "raised": sorted(cats), "missing": sorted(want - cats), "extra": sorted(cats - want),
                         "state": inv.state})
    return {"recall_pct": round(100 * hit / exp, 1) if exp else None, "expected": exp, "found": hit,
            "invoices_evaluated": len(rows), "rows": rows}


async def run_evaluation(org_id: uuid.UUID, started_by: str) -> list[uuid.UUID]:
    status = provider_status()
    docs = {}
    for sc in dataset.SCENARIOS:
        if sc.duplicate_of:
            continue  # same document as another case; no extraction signal
        data, _, mime = dataset.render(sc)
        docs[sc.key] = (sc, normalize_document(data, mime))
    ids = []
    for pipeline in ("deterministic_baseline", "ai_assisted"):
        cases, prov, model, mode = [], "rules", "deterministic-rules-v1", "deterministic"
        for key, (sc, doc) in docs.items():
            t0 = time.perf_counter()
            try:
                if pipeline == "deterministic_baseline":
                    ext, cost = extract_with_rules(doc), "0"
                else:
                    req = StructuredRequest(task="evaluation_extraction", system=EXTRACTION_SYSTEM,
                                            user=build_user_prompt(doc), schema=InvoiceExtraction, max_tokens=16000)
                    res = await run_structured(org_id, req, demo=lambda d=doc: extract_with_rules(d))
                    prov, model, mode = res.provider, res.model, res.mode
                    if not res.output:
                        raise RuntimeError(res.error or res.status)
                    ext = res.output
                    async with tenant_session(org_id) as s:
                        inv_row = await s.get(AIInvocation, res.invocation_id)
                        cost = str(inv_row.cost_usd if inv_row else 0)
                case = score_case(sc, doc, ext)
            except Exception as e:  # noqa: BLE001
                case = {"error": str(e)[:300]}
            case.update({"scenario": key, "render": sc.render, "latency_ms": round((time.perf_counter() - t0) * 1000, 1),
                         "cost_usd": cost})
            cases.append(case)
        metrics = aggregate(cases)
        if pipeline == "ai_assisted" and mode != "live_model":
            metrics["note"] = ("No model provider configured: the AI-assisted arm ran on the labelled deterministic "
                               "demo provider, so it is identical to the baseline. Configure a provider to compare.")
        if pipeline == "deterministic_baseline":
            metrics["pipeline_outcomes"] = await outcome_recall(org_id)
        async with tenant_session(org_id) as s:
            run = EvaluationRun(org_id=org_id, dataset="demo-labelled-v1", dataset_hash=dataset_hash(),
                                pipeline=pipeline, provider=prov, model=model, mode=mode,
                                config={"provider_status": status, "review_threshold": REVIEW_THRESHOLD},
                                status="completed", metrics=metrics, per_case=cases, started_by=started_by,
                                finished_at=datetime.now(UTC))
            s.add(run)
            await s.flush()
            ids.append(run.id)
    return ids
