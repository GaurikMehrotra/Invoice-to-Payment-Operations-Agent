"""Shared router helpers. Money is always serialized as a decimal *string* (never a binary float)."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ..deps import Page, RequestContext, Tenant, pagination, requires  # noqa: F401 - re-exported


def ser(v: Any) -> Any:
    if isinstance(v, Decimal):
        return format(v, "f")
    if isinstance(v, (uuid.UUID,)):
        return str(v)
    if isinstance(v, (datetime, date)):
        return v.isoformat()
    if isinstance(v, bytes):
        return None
    if isinstance(v, dict):
        return {str(k): ser(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [ser(x) for x in v]
    return v


def row(obj: Any, *, exclude: set[str] | None = None, extra: dict | None = None) -> dict:
    """ORM object → JSON-safe dict of its columns."""
    ex = exclude or set()
    out = {c.key: ser(getattr(obj, c.key)) for c in obj.__table__.columns if c.key not in ex}
    if extra:
        out.update(ser(extra))
    return out


def page(items: list, total: int, p: Page) -> dict:
    return {"items": items, "total": total, "limit": p.limit, "offset": p.offset}


Dep = tuple[AsyncSession, RequestContext]
PageDep = Depends(pagination)
