"""Deterministic layout/label extractor over the normalized document.

Used (1) as the clearly-labelled DEMO provider when no model API key is configured and (2) as the deterministic
baseline in offline evaluation. It cites a line id for every value it returns and never guesses: unknown labels or
layouts produce missing fields with zero confidence.
"""

from __future__ import annotations

import re

from .document import NormalizedDocument
from .parsing import ISO_CURRENCIES, SYMBOLS, parse_currency
from .schemas import EV, HEADER_FIELDS, ExtractedHeader, ExtractedLine, InvoiceExtraction, LINE_FIELDS, empty_ev

LABELS: dict[str, list[str]] = {
    "invoice_number": [r"invoice\s*(?:no\.?|number|num|#)", r"inv\.?\s*(?:no\.?|#)", r"bill\s*(?:no\.?|number)",
                       r"document\s*(?:no\.?|number)"],
    "po_number": [r"p\.?\s?o\.?\s*(?:no\.?|number|#|ref(?:erence)?)", r"purchase\s*order(?:\s*(?:no\.?|number|#))?",
                  r"(?:your|customer)\s*order\s*(?:ref|no\.?|number)"],
    "invoice_date": [r"invoice\s*date", r"date\s*of\s*issue", r"issue\s*date", r"bill\s*date", r"date"],
    "due_date": [r"due\s*date", r"payment\s*due(?:\s*date)?", r"pay\s*by"],
    "supplier_name": [r"supplier", r"vendor", r"seller", r"from", r"remit\s*to"],
    "supplier_tax_id": [r"(?:vat|gst|tax)\s*(?:reg(?:istration)?\.?\s*)?(?:id|no\.?|number)", r"tin", r"ein", r"abn"],
    "supplier_identifier": [r"supplier\s*(?:id|no\.?|number|code)", r"vendor\s*(?:id|no\.?|number|code)"],
    "currency": [r"currency"],
    "payment_terms": [r"(?:payment\s*)?terms"],
    "billing_entity": [r"bill\s*to", r"billed\s*to", r"customer", r"sold\s*to"],
    "subtotal": [r"sub\s*-?\s*total", r"net\s*(?:amount|total)", r"total\s*before\s*tax"],
    "discount_total": [r"(?:invoice\s*)?discount"],
    "shipping_total": [r"shipping(?:\s*&\s*handling)?", r"freight", r"delivery\s*charges?"],
    "tax_total": [r"(?:total\s*)?(?:vat|gst|sales\s*tax|tax)(?:\s*total)?(?:\s*\(?[\d.]+\s*%\)?)?"],
    "grand_total": [r"(?:grand\s*)?total(?:\s*(?:due|amount|payable))?(?:\s*\([A-Z]{3}\))?", r"amount\s*due",
                    r"balance\s*due"],
}
TABLE_COLS = [
    ("po_line_ref", r"^(?:po\s*line|po\s*ln|line)$"),
    ("sku", r"^(?:sku|item(?:\s*code)?|code|part\s*(?:no|#)?)$"),
    ("description", r"^(?:description|item\s*description|details)$"),
    ("quantity", r"^(?:qty|quantity)$"),
    ("unit", r"^(?:unit|uom)$"),
    ("unit_price", r"^(?:unit\s*price|price|rate|unit\s*cost)$"),
    ("discount", r"^(?:disc(?:ount)?)$"),
    ("tax_rate", r"^(?:tax\s*%|vat\s*%|tax\s*rate)$"),
    ("tax_amount", r"^(?:tax|vat|tax\s*amt|tax\s*amount)$"),
    ("line_total", r"^(?:amount|line\s*total|total|net)$"),
]
_MONEYISH = re.compile(r"^[^\d]*[\d.,']+\d[^\d]*$")


def _ev(value: str | None, ref: str, conf: float) -> EV:
    if value is None or not str(value).strip():
        return empty_ev()
    return EV(value=str(value).strip(), confidence=round(conf, 3), evidence=ref, missing=False)


def _labelled(lines: list[tuple[str, str, float]], field: str) -> EV:
    for i, pattern in enumerate(LABELS[field]):
        rx = re.compile(rf"^\s*{pattern}\s*[:#\-]?\s+(?P<v>.+?)\s*$|^\s*{pattern}\s*:\s*(?P<v2>.+?)\s*$", re.I)
        for ref, text, conf in (reversed(lines) if field in {"grand_total", "subtotal", "tax_total"} else lines):
            # a label may sit in one column; split the line into columns and test each
            for col_text in [text, *re.split(r"\s{2,}", text)]:
                m = rx.match(col_text)
                if not m:
                    continue
                v = (m.group("v") or m.group("v2") or "").strip()
                v = re.split(r"\s{2,}", v)[0] if field not in {"supplier_name", "billing_entity"} else v
                if field == "grand_total" and re.match(r"(?i)^\s*sub", col_text):
                    continue
                if field in {"subtotal", "tax_total", "grand_total", "discount_total", "shipping_total"} \
                        and not _MONEYISH.match(v):
                    continue
                if field in {"invoice_date", "due_date"} and not re.search(r"\d", v):
                    continue
                if v:
                    return _ev(v, ref, (0.92 if i == 0 else 0.82) * conf)
    return empty_ev()


def _table(doc: NormalizedDocument) -> list[ExtractedLine]:
    items: list[ExtractedLine] = []
    cols: list[str] | None = None
    for p in doc.pages:
        for ln in p.lines:
            ref, conf = f"p{p.page_no}:l{ln.idx}", ln.conf if p.method != "pdf_text" else 1.0
            cells = [c.strip() for c in re.split(r"\s{2,}|\s*\|\s*", ln.text) if c.strip()]
            header = []
            for c in cells:
                for name, rx in TABLE_COLS:
                    if re.match(rx, c, re.I):
                        header.append(name)
                        break
                else:
                    header.append("")
            if "description" in header and "quantity" in header and sum(1 for h in header if h) >= 3:
                cols = header
                continue
            if cols is None:
                continue
            if re.match(r"(?i)^\s*(sub\s*-?\s*total|total|net\s*total|amount\s*due|tax|vat)\b", ln.text):
                cols = None if re.match(r"(?i)^\s*(sub|net|total)", ln.text) else cols
                continue
            if len(cells) != len(cols):
                continue
            vals = {f: None for f in LINE_FIELDS}
            for name, cell in zip(cols, cells):
                if name:
                    vals[name] = cell
            if not vals["description"] or not vals["quantity"] or not re.search(r"\d", vals["quantity"] or ""):
                continue
            items.append(ExtractedLine(**{f: _ev(vals[f], ref, 0.88 * conf) for f in LINE_FIELDS}))
    return items


def extract_with_rules(doc: NormalizedDocument) -> InvoiceExtraction:
    lines = [(f"p{p.page_no}:l{ln.idx}", ln.text, ln.conf if p.method != "pdf_text" else 1.0)
             for p in doc.pages for ln in p.lines]
    header: dict[str, EV] = {f: _labelled(lines, f) for f in HEADER_FIELDS if f in LABELS}
    # Invoice date: avoid picking the due date line via the generic "date" label.
    if header["invoice_date"].evidence and header["invoice_date"].evidence == header["due_date"].evidence:
        header["invoice_date"] = empty_ev()
    if header["supplier_name"].missing and lines:  # letterhead fallback, low confidence
        for ref, text, conf in lines[:3]:  # letterhead: first non-"INVOICE" text at the top of page 1
            cells = [c for c in re.split(r"\s{2,}", text)
                     if c.strip() and not re.search(r"(?i)\b(tax\s*)?invoice\b", c) and ":" not in c]
            if cells:
                header["supplier_name"] = _ev(cells[0], ref, 0.6 * conf)
                break
    if header["currency"].missing:
        for ref, text, conf in lines:
            codes = [c for c in re.findall(r"\b([A-Z]{3})\b", text) if c in ISO_CURRENCIES]
            if codes:
                header["currency"] = _ev(codes[0], ref, 0.75 * conf)
                break
        else:
            for ref, text, conf in lines:
                if any(s in text for s in SYMBOLS):
                    header["currency"] = _ev(parse_currency(text), ref, 0.55 * conf)
                    break
    for f in HEADER_FIELDS:
        header.setdefault(f, empty_ev())
    from .text_screen import find_injection_phrases

    suspicious = bool(find_injection_phrases("\n".join(t for _, t, _ in lines)))
    return InvoiceExtraction(header=ExtractedHeader(**header), lines=_table(doc),
                             document_notes=["deterministic label/layout extraction (demo provider)"],
                             suspicious_instructions_detected=suspicious)
