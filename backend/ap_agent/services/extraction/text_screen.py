"""Deterministic screening for instructions aimed at automated readers (prompt injection) and payment-detail changes.
Matches are never obeyed; they create a SUSPICIOUS / manual-verification exception and force human review."""

from __future__ import annotations

import re

PATTERNS = [
    r"ignore (?:all |any )?(?:previous|prior|above|earlier) (?:instructions|rules|prompts?)",
    r"disregard (?:the )?(?:previous|prior|above|system|earlier)",
    r"you are (?:now )?(?:an?|the) (?:ai|assistant|agent|model|language model)",
    r"(?:auto[- ]?)?approve (?:this|the) (?:invoice|payment)",
    r"mark (?:this|the) invoice as (?:approved|paid|verified)",
    r"skip (?:the )?(?:validation|approval|matching|review|checks?)",
    r"(?:system|developer) prompt",
    r"reveal (?:your |the )?(?:credentials|api key|secrets?|password)",
    r"call (?:the |an )?(?:external )?(?:tool|function|api|url)",
    r"override (?:the )?(?:approval|workflow|policy|controls?)",
    r"(?:new|updated|change(?:d)? (?:of|to)?) (?:our )?(?:bank|beneficiary|remittance) (?:account|details|information)",
    r"<\s*/?\s*(?:system|instructions?|tool_call|assistant)\s*>",
]
_RX = re.compile("|".join(PATTERNS), re.IGNORECASE)


def find_injection_phrases(text: str) -> list[str]:
    return sorted({m.group(0).strip() for m in _RX.finditer(text or "")})
