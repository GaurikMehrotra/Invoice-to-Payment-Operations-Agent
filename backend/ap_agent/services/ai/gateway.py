"""AI gateway: limits, retries (integration_core.retry_async), schema validation and invocation tracking.

Every model call in the application goes through `run_structured`. It enforces the monthly cost ceiling and the
per-invoice request cap, retries only transient failures with bounded backoff, validates the output against the
Pydantic schema and records an `ai_invocations` row (provider, model, mode, task, tokens, cost, duration, retries,
status, error category) in its own transaction so failures are recorded even when the caller rolls back.
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from integration_core import (PermanentError, RateLimitedError, RetryPolicy, TransientError, get_correlation_id,
                              retry_async)
from pydantic import BaseModel
from sqlalchemy import func, select

from ...adapters.metrics import metrics
from ...config import get_settings
from ...db import tenant_session
from ...models import AIInvocation
from .base import DEMO, ProviderError, StructuredRequest, Usage
from .providers import DemoProvider, build_provider

_provider = None


def provider():
    global _provider
    if _provider is None:
        try:
            _provider = build_provider()
        except ProviderError:
            _provider = DemoProvider()  # misconfiguration must not stop the app; status endpoint reports it
    return _provider


def provider_status() -> dict:
    s = get_settings()
    p = provider()
    configured = s.ai_provider
    note = None
    if configured != "demo" and p.mode == DEMO:
        note = f"AP_AI_PROVIDER={configured} is misconfigured; using the deterministic DEMO provider"
    return {"provider": p.name, "model": p.model, "mode": p.mode, "configured_provider": configured,
            "is_demo": p.mode == DEMO, "note": note,
            "label": "DEMO — deterministic rules, not a model response" if p.mode == DEMO else f"{p.name} · {p.model}",
            "monthly_cost_limit_usd": s.ai_monthly_cost_limit_usd,
            "max_requests_per_invoice": s.ai_max_requests_per_invoice}


@dataclass
class AIResult:
    output: BaseModel | None
    invocation_id: uuid.UUID
    provider: str
    model: str
    mode: str
    status: str
    error: str | None = None


class AILimitExceeded(Exception):
    pass


async def _check_limits(org_id: uuid.UUID, invoice_id: uuid.UUID | None) -> str | None:
    s = get_settings()
    month_start = datetime.now(UTC).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    async with tenant_session(org_id) as session:
        spent = (await session.execute(select(func.coalesce(func.sum(AIInvocation.cost_usd), 0)).where(
            AIInvocation.org_id == org_id, AIInvocation.created_at >= month_start))).scalar_one()
        if Decimal(spent) >= Decimal(str(s.ai_monthly_cost_limit_usd)):
            return f"monthly AI cost limit reached ({spent} USD)"
        if invoice_id:
            n = (await session.execute(select(func.count()).select_from(AIInvocation).where(
                AIInvocation.invoice_id == invoice_id, AIInvocation.mode != DEMO))).scalar_one()
            if n >= s.ai_max_requests_per_invoice:
                return f"per-invoice AI request limit reached ({n})"
    return None


async def run_structured(org_id: uuid.UUID, req: StructuredRequest, *, invoice_id: uuid.UUID | None = None,
                         agent_run_id: uuid.UUID | None = None,
                         demo: Callable[[], BaseModel] | None = None) -> AIResult:
    p = provider()
    t0 = time.perf_counter()
    usage = Usage()
    status, err_cat, err, output, attempts = "succeeded", None, None, None, 1
    limit_msg = None if p.mode == DEMO else await _check_limits(org_id, invoice_id)
    if limit_msg:
        status, err_cat, err = "blocked_limit", "limit", limit_msg
    else:
        last: list[ProviderError] = []  # retry_async re-raises its own classified error without the cause

        tries = [0]

        async def call():
            tries[0] += 1
            try:
                if p.mode == DEMO:
                    return await p.structured(req, demo=demo)
                return await p.structured(req)
            except ProviderError as e:
                last.append(e)
                if e.category == "rate_limited":
                    raise RateLimitedError(str(e)) from e
                if e.retryable:
                    raise TransientError(str(e)) from e
                raise PermanentError(str(e)) from e

        try:
            (output, usage), attempts = await retry_async(
                call, RetryPolicy(max_attempts=get_settings().ai_max_retries + 1, base_delay=1.0, max_delay=20),
                timeout=get_settings().ai_timeout_seconds * 2)
        except Exception as e:  # classified below; never leaks provider internals
            attempts = max(attempts, tries[0])
            cause = last[-1] if last else (e.__cause__ if isinstance(e.__cause__, ProviderError) else None)
            err_cat = cause.category if cause else type(e).__name__
            status = "rejected_output" if err_cat == "schema_validation" else "failed"
            err = str(cause or e)[:500]
    dur = (time.perf_counter() - t0) * 1000
    inv = AIInvocation(org_id=org_id, invoice_id=invoice_id, agent_run_id=agent_run_id, provider=p.name, model=p.model,
                       mode=p.mode, task=req.task, status=status, error_category=err_cat,
                       input_tokens=usage.input_tokens, output_tokens=usage.output_tokens, cost_usd=usage.cost_usd,
                       cost_source=usage.cost_source, duration_ms=dur, retries=max(0, attempts - 1),
                       correlation_id=get_correlation_id())
    async with tenant_session(org_id) as session:
        session.add(inv)
    metrics.increment("ai.invocations", task=req.task, status=status, mode=p.mode)
    metrics.observe("ai.duration_ms", dur, task=req.task)
    return AIResult(output=output, invocation_id=inv.id, provider=p.name, model=p.model, mode=p.mode, status=status,
                    error=err)
