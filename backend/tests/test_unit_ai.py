"""AI provider behaviour (no network), demo explanation, and the MCP tool surface."""

from __future__ import annotations

import types

import httpx
import pytest
from integration_core import PermanentError, RetryPolicy, TransientError, retry_async
from pydantic import BaseModel, ValidationError

from ap_agent.services.agent import tools
from ap_agent.services.agent.investigation import demo_explanation
from ap_agent.services.ai.base import ProviderError, StructuredRequest
from ap_agent.services.ai.providers import AnthropicProvider


class _Out(BaseModel):
    x: str


class _FakeMessages:
    def __init__(self, behaviour: str):
        self.behaviour, self.calls = behaviour, []

    async def create(self, **kw):
        import anthropic
        self.calls.append(kw)
        req = httpx.Request("POST", "https://api.invalid/v1/messages")
        if self.behaviour == "timeout":
            raise anthropic.APITimeoutError(request=req)
        if self.behaviour == "overloaded":
            raise anthropic.APIStatusError("overloaded", response=httpx.Response(529, request=req), body=None)
        if self.behaviour == "auth":
            raise anthropic.AuthenticationError("bad key", response=httpx.Response(401, request=req), body=None)
        text = '{"x": "ok"}' if self.behaviour == "ok" else ""
        return types.SimpleNamespace(
            stop_reason="end_turn" if self.behaviour == "ok" else "refusal",
            content=[types.SimpleNamespace(type="text", text=text)],
            usage=types.SimpleNamespace(input_tokens=10, output_tokens=5))


async def _call_with_gateway_retry(behaviour: str):
    """Mirror of the gateway's classification: retryable ProviderError -> TransientError, else PermanentError."""
    p = AnthropicProvider(api_key="test-dummy", model=None)
    fake = _FakeMessages(behaviour)
    p.client = types.SimpleNamespace(messages=fake)

    async def call():
        try:
            return await p.structured(StructuredRequest(task="t", system="s", user="u", schema=_Out, max_tokens=50))
        except ProviderError as e:
            raise (TransientError if e.retryable else PermanentError)(e.category) from e

    try:
        result, _attempts = await retry_async(call, RetryPolicy(max_attempts=3, base_delay=0.001, max_delay=0.002))
        return result, fake
    except Exception as e:  # noqa: BLE001
        return e, fake


async def test_refusal_is_final_and_not_retried():
    err, fake = await _call_with_gateway_retry("refusal")
    assert isinstance(err, PermanentError) and str(err) == "refusal"
    assert len(fake.calls) == 1


async def test_no_fallback_parameters_are_sent():
    _, fake = await _call_with_gateway_retry("ok")
    kw = fake.calls[0]
    assert "fallbacks" not in kw and "betas" not in kw
    assert kw["model"] == "claude-opus-5-5" and kw["thinking"] == {"type": "adaptive"}


@pytest.mark.parametrize("behaviour", ["timeout", "overloaded"])
async def test_technical_errors_are_retried_on_same_model(behaviour):
    err, fake = await _call_with_gateway_retry(behaviour)
    assert isinstance(err, TransientError) or getattr(err, "is_transient", False)
    assert len(fake.calls) == 3
    assert {c["model"] for c in fake.calls} == {"claude-opus-5-5"}


async def test_authentication_error_not_retried():
    err, fake = await _call_with_gateway_retry("auth")
    assert isinstance(err, PermanentError) and len(fake.calls) == 1


async def test_valid_output_parses():
    (out, usage), fake = await _call_with_gateway_retry("ok")
    assert out == _Out(x="ok") and usage.input_tokens == 10


# --- demo explanation ---------------------------------------------------------------------------------------------
def _state(n_exceptions: int):
    excs = [{"id": f"e{i}", "severity": "high", "title": f"Problem {i}", "category": cat}
            for i, cat in enumerate(["price_variance", "amount_mismatch", "missing_goods_receipt",
                                     "insufficient_received_quantity"][:n_exceptions])]
    bundle = [{"ref": "match_line:1", "label": "line 1", "value": "invoice 92.00 vs PO 85.00"},
              {"ref": "check:total", "label": "total", "value": "fail"},
              {"ref": "po_line:1", "label": "PO line", "value": "85.00"},
              *[{"ref": f"exception:{e['id']}", "label": e["title"], "value": e["category"]} for e in excs]]
    return {"tool_results": {"get_invoice": {"data": {"reference": "INV-1", "open_exceptions": excs,
                                                      "match_status": "mismatch", "duplicate_status": "none"}}},
            "bundle": bundle}


@pytest.mark.parametrize("n", [1, 2, 4])
def test_demo_explanation_has_no_repeated_statements(n):
    ex = demo_explanation(_state(n))
    stmts = [c.statement for c in ex.deterministic_results]
    assert len(stmts) == len(set(stmts)) == 1
    assert len(ex.observed_facts) == n
    hyps = [h.statement for h in ex.hypotheses]
    assert len(hyps) == len(set(hyps))
    assert ex.summary.startswith("DEMO (deterministic template, not a model)")
    assert ex.requires_human_review is True and ex.suggested_exception is None


def test_demo_explanation_without_exceptions():
    ex = demo_explanation(_state(0))
    assert ex.deterministic_results == [] and len(ex.observed_facts) == 1


# --- MCP tool surface ---------------------------------------------------------------------------------------------
EXPECTED_TOOLS = {"get_invoice", "find_purchase_order", "compare_receipt", "draft_exception", "request_approval"}


def test_tool_registry_is_exactly_five():
    assert set(tools.IMPL) == EXPECTED_TOOLS
    assert set(tools.json_schemas()) == EXPECTED_TOOLS


async def test_mcp_server_exposes_exactly_five_tools():
    from ap_agent.mcp_server import build_server
    listed = await build_server(False).list_tools()
    assert {t.name for t in listed} == EXPECTED_TOOLS


def test_tool_inputs_forbid_extra_fields():
    with pytest.raises(ValidationError):
        tools.RequestApprovalIn(invoice_id="00000000-0000-0000-0000-000000000001", idempotency_key="k" * 16,
                                decision="approve")
    with pytest.raises(ValidationError):
        tools.DraftExceptionIn(invoice_id="00000000-0000-0000-0000-000000000001", category="not_a_category",
                               description="x" * 20, evidence_refs=["a"], idempotency_key="k" * 16)
