"""Deterministic parsing of printed values (money, quantities, dates, currencies). No floats anywhere."""

from __future__ import annotations

import re
from datetime import date, datetime
from decimal import Decimal, InvalidOperation

ISO_CURRENCIES = {"USD", "EUR", "GBP", "JPY", "INR", "AUD", "CAD", "CHF", "SGD", "NZD", "SEK", "NOK", "DKK", "CNY", "HKD",
                  "ZAR", "MXN", "BRL", "AED", "PLN"}
SYMBOLS = {"$": "USD", "€": "EUR", "£": "GBP", "¥": "JPY", "₹": "INR"}
DATE_FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%m/%d/%Y", "%d.%m.%Y", "%d %b %Y", "%d %B %Y", "%b %d, %Y", "%B %d, %Y",
                "%d-%b-%Y", "%Y/%m/%d", "%b %d %Y", "%d %b, %Y")


def parse_decimal(raw: str | None) -> Decimal | None:
    if raw is None:
        return None
    s = str(raw).strip()
    neg = s.startswith("(") and s.endswith(")") or s.startswith("-") or s.endswith("-")
    s = re.sub(r"[^\d,.'’]", "", s).replace("'", "").replace("’", "")
    if not s or not re.search(r"\d", s):
        return None
    if re.fullmatch(r"\d{1,3}(\.\d{3})+,\d{1,4}", s) or re.fullmatch(r"\d+,\d{1,2}", s):
        s = s.replace(".", "").replace(",", ".")  # 1.234,56 / 12,50
    else:
        s = s.replace(",", "")
    try:
        v = Decimal(s)
    except InvalidOperation:
        return None
    return -v if neg else v


def parse_percent(raw: str | None) -> Decimal | None:
    return parse_decimal(raw.replace("%", "")) if raw else None


def parse_date(raw: str | None) -> date | None:
    if not raw:
        return None
    s = re.sub(r"\s+", " ", raw.strip().rstrip(".")).replace("Sept", "Sep")
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def parse_currency(raw: str | None) -> str | None:
    if not raw:
        return None
    s = raw.strip().upper()
    m = re.search(r"\b([A-Z]{3})\b", s)
    if m and m.group(1) in ISO_CURRENCIES:
        return m.group(1)
    for sym, code in SYMBOLS.items():
        if sym in raw:
            return code
    return None


def normalize_invoice_number(raw: str | None) -> str | None:
    if not raw:
        return None
    s = re.sub(r"[^A-Za-z0-9]", "", raw).upper()
    return s.lstrip("0") or s or None


def normalize_name(raw: str | None) -> str:
    if not raw:
        return ""
    s = raw.lower()
    s = re.sub(r"[^a-z0-9 ]", " ", s)
    s = re.sub(r"\b(inc|ltd|llc|gmbh|plc|co|corp|corporation|limited|company|the|sa|bv|pty)\b", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def normalize_tax_id(raw: str | None) -> str:
    return re.sub(r"[^A-Z0-9]", "", (raw or "").upper())
