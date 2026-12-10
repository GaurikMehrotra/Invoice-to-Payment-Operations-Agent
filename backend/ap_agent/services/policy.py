"""Tenant-configurable deterministic policies (stored as non-secret JSON on the organization). The application ships no
jurisdiction's tax rules as globally correct: tax checks are whatever the tenant configures."""

from __future__ import annotations

import copy
from decimal import ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal

DEFAULTS: dict = {
    "rounding": {"mode": "ROUND_HALF_UP", "line_tolerance_minor_units": 1, "header_tolerance_minor_units": 2},
    "tax": {
        "enabled": True,
        "allowed_rates": ["0", "5", "10", "20"],
        "require_supplier_tax_id_when_taxed": True,
        "rate_source": "invoice_line",  # compare against PO line tax rate in matching as well
        "tolerance_minor_units": 2,
        "disclaimer": "Configured tenant checks only; not legal or tax advice.",
    },
    "po_policy": {"required": True, "exempt_below_amount": None},
    "matching": {
        "price_tolerance_pct": "2.0", "price_tolerance_abs": "1.00",
        "qty_tolerance_pct": "0", "amount_tolerance_abs": "1.00",
        "over_receipt_policy": "block",  # block | warn
        "three_way": True,
    },
    "duplicates": {"potential_threshold": 0.6, "review_threshold": 0.45, "date_window_days": 45,
                   "amount_tolerance_pct": "1.0"},
    "dates": {"max_future_days": 7, "max_age_days": 400, "due_date_terms_tolerance_days": 5},
    "extraction": {"review_threshold": 0.75, "block_below_confidence": 0.5},
    "documents": {"ocr_enabled": True, "ocr_dpi": 200, "allowed_types": ["pdf", "png", "jpeg", "tiff"]},
    "risk": {"high_value_amount": "10000"},
}

CURRENCY_DECIMALS = {"JPY": 0, "KRW": 0, "CLP": 0, "ISK": 0, "BHD": 3, "KWD": 3, "OMR": 3, "JOD": 3, "TND": 3}
ROUNDING_MODES = {"ROUND_HALF_UP": ROUND_HALF_UP, "ROUND_HALF_EVEN": ROUND_HALF_EVEN}


def merged(settings: dict | None) -> dict:
    out = copy.deepcopy(DEFAULTS)
    for k, v in (settings or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k].update(v)
        else:
            out[k] = v
    return out


def decimals(currency: str | None) -> int:
    return CURRENCY_DECIMALS.get((currency or "").upper(), 2)


def quantum(currency: str | None) -> Decimal:
    return Decimal(1).scaleb(-decimals(currency))


def rnd(value: Decimal, currency: str | None, policy: dict) -> Decimal:
    return value.quantize(quantum(currency), rounding=ROUNDING_MODES[policy["rounding"]["mode"]])


def rounding_policy_record(currency: str | None, policy: dict) -> dict:
    q = quantum(currency)
    return {"mode": policy["rounding"]["mode"], "currency": currency, "decimals": decimals(currency),
            "line_tolerance": str(q * policy["rounding"]["line_tolerance_minor_units"]),
            "header_tolerance": str(q * policy["rounding"]["header_tolerance_minor_units"])}
