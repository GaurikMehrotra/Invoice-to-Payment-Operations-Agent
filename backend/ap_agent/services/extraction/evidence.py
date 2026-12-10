"""Verify that every evidence reference returned by an extractor exists in the stored document and that the cited
line actually contains the value. Unverified values keep their text but lose confidence and require review."""

from __future__ import annotations

import re

from .document import NormalizedDocument
from .parsing import parse_date, parse_decimal
from .schemas import DATE_FIELDS, EV, NUMBER_FIELDS

UNVERIFIED_CONFIDENCE_CAP = 0.35


def _squash(s: str) -> str:
    return re.sub(r"[\s,.'’$€£¥₹:#-]", "", s or "").lower()


def value_in_line(field: str, value: str, line_text: str) -> bool:
    if _squash(value) and _squash(value) in _squash(line_text):
        return True
    base = field.split(".")[-1]
    if base in NUMBER_FIELDS:
        target = parse_decimal(value)
        if target is None:
            return False
        for tok in re.findall(r"[-(]?[\d][\d.,'’]*\d?\)?%?", line_text):
            v = parse_decimal(tok.rstrip("%"))
            if v is not None and v == target:
                return True
    if base in DATE_FIELDS:
        target = parse_date(value)
        if target is None:
            return False
        for m in re.finditer(r"[0-9A-Za-z]{1,9}[ ./-][0-9A-Za-z]{1,9}[ ./,-]{1,2}\d{2,4}", line_text):
            if parse_date(m.group(0)) == target:
                return True
    return False


def verify(doc: NormalizedDocument, field: str, ev: EV) -> tuple[bool, str | None, int | None, list | None]:
    """Returns (verified, source_text, page_no, bbox)."""
    if ev.value is None or not ev.evidence:
        return False, None, None, None
    hit = doc.line(ev.evidence)
    if not hit:
        return False, None, None, None
    page, line = hit
    return value_in_line(field, ev.value, line.text), line.text, page.page_no, list(line.bbox)
