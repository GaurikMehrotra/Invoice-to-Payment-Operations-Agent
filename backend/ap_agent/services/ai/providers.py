"""Concrete providers: Anthropic, OpenAI, OpenAI-compatible endpoints, Google Gemini and the labelled deterministic demo
provider."""

from __future__ import annotations

import json
from collections.abc import Callable
from decimal import Decimal

from pydantic import BaseModel, ValidationError

from ...config import get_settings
from .base import DEMO, LIVE, PRICES, ProviderError, StructuredRequest, Usage, strict_json_schema


def _estimate(model: str, inp: int, out: int) -> Decimal:
    s = get_settings()
    pin = getattr(s, "ai_price_input_per_mtok", None)
    pout = getattr(s, "ai_price_output_per_mtok", None)
    if pin is not None and pout is not None:
        return (Decimal(str(pin)) * inp + Decimal(str(pout)) * out) / Decimal(1_000_000)
    p = PRICES.get(model)
    if not p:
        return Decimal("0")
    return (p[0] * inp + p[1] * out) / Decimal(1_000_000)


def _validate(schema: type[BaseModel], text: str) -> BaseModel:
    try:
        return schema.model_validate_json(text)
    except ValidationError as e:
        raise ProviderError(f"model output failed schema validation: {e.error_count()} errors",
                            category="schema_validation") from e


class AnthropicProvider:
    name = "anthropic"
    mode = LIVE

    def __init__(self, api_key: str | None, model: str | None):
        import anthropic

        self._anthropic = anthropic
        s = get_settings()
        # With api_key=None the SDK resolves credentials from the environment (ANTHROPIC_API_KEY, profiles).
        self.client = anthropic.AsyncAnthropic(api_key=api_key, timeout=s.ai_timeout_seconds, max_retries=0)
        self.model = model or "claude-opus-5-5"

    async def structured(self, req: StructuredRequest) -> tuple[BaseModel, Usage]:
        a = self._anthropic
        try:
            resp = await self.client.messages.create(
                model=self.model, max_tokens=req.max_tokens, system=req.system,
                messages=[{"role": "user", "content": req.user}],
                thinking={"type": "adaptive"}, output_config={
                    "effort": "medium",
                    "format": {"type": "json_schema", "schema": strict_json_schema(req.schema)}})
            # No refusal fallback: a policy refusal is final and is never re-sent to another model. Only technical
            # failures (timeouts, connection errors, 429, 5xx/overloaded) are marked retryable below.
        except a.RateLimitError as e:
            raise ProviderError("rate limited by provider", "rate_limited", True) from e
        except a.APITimeoutError as e:
            raise ProviderError("provider timeout", "timeout", True) from e
        except a.APIConnectionError as e:
            raise ProviderError("provider connection error", "transient", True) from e
        except a.AuthenticationError as e:
            raise ProviderError("provider authentication failed", "authentication") from e
        except a.BadRequestError as e:
            raise ProviderError(f"provider rejected request: {e.message[:200]}", "bad_request") from e
        except a.APIStatusError as e:
            raise ProviderError(f"provider error {e.status_code}", "transient" if e.status_code >= 500 else
                                "provider_error", e.status_code >= 500) from e
        usage = Usage(resp.usage.input_tokens, resp.usage.output_tokens,
                      _estimate(self.model, resp.usage.input_tokens, resp.usage.output_tokens))
        if resp.stop_reason == "refusal":  # non-retryable; recorded as a failed invocation, no substitution
            raise ProviderError("model declined the request", "refusal", retryable=False)
        if resp.stop_reason == "max_tokens":
            raise ProviderError("model output truncated (max_tokens)", "truncated")
        text = "".join(b.text for b in resp.content if b.type == "text")
        return _validate(req.schema, text), usage


class OpenAIProvider:
    """OpenAI and OpenAI-compatible chat-completions endpoints with JSON-schema response format."""

    mode = LIVE

    def __init__(self, api_key: str | None, model: str | None, base_url: str | None, name: str = "openai"):
        import openai

        if not model:
            raise ProviderError("AP_AI_MODEL is required for OpenAI / OpenAI-compatible providers", "configuration")
        self._openai = openai
        s = get_settings()
        self.client = openai.AsyncOpenAI(api_key=api_key, base_url=base_url, timeout=s.ai_timeout_seconds, max_retries=0)
        self.model, self.name = model, name

    async def structured(self, req: StructuredRequest) -> tuple[BaseModel, Usage]:
        o = self._openai
        try:
            resp = await self.client.chat.completions.create(
                model=self.model, max_tokens=req.max_tokens,
                messages=[{"role": "system", "content": req.system}, {"role": "user", "content": req.user}],
                response_format={"type": "json_schema", "json_schema": {
                    "name": req.schema.__name__, "strict": True, "schema": strict_json_schema(req.schema)}})
        except o.RateLimitError as e:
            raise ProviderError("rate limited by provider", "rate_limited", True) from e
        except o.APITimeoutError as e:
            raise ProviderError("provider timeout", "timeout", True) from e
        except o.APIConnectionError as e:
            raise ProviderError("provider connection error", "transient", True) from e
        except o.AuthenticationError as e:
            raise ProviderError("provider authentication failed", "authentication") from e
        except o.APIStatusError as e:
            raise ProviderError(f"provider error {e.status_code}", "transient" if e.status_code >= 500 else
                                "provider_error", e.status_code >= 500) from e
        u = resp.usage
        usage = Usage(getattr(u, "prompt_tokens", 0) or 0, getattr(u, "completion_tokens", 0) or 0)
        usage.cost_usd = _estimate(self.model, usage.input_tokens, usage.output_tokens)
        choice = resp.choices[0]
        if getattr(choice.message, "refusal", None):
            raise ProviderError("model declined the request", "refusal")
        return _validate(req.schema, choice.message.content or ""), usage


# Gemini finish reasons that mean the model or its safety system declined: final, never retried, never substituted.
_GEMINI_DECLINED = {"SAFETY", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII", "RECITATION", "IMAGE_SAFETY",
                    "IMAGE_PROHIBITED_CONTENT"}


class GeminiProvider:
    """Google Gemini through the official google-genai SDK (Google AI Studio API key), with JSON-schema output.

    Same contract as the other live providers: a policy block is a final `refusal`; only rate limits, timeouts,
    connection and 5xx errors are retryable (on the same model). Cost is 0 unless prices are configured
    (AP_AI_PRICE_INPUT_PER_MTOK / AP_AI_PRICE_OUTPUT_PER_MTOK), e.g. on the free tier.
    """

    name = "gemini"
    mode = LIVE

    def __init__(self, api_key: str | None, model: str | None):
        from google import genai
        from google.genai import errors, types

        if not model:
            raise ProviderError("AP_AI_MODEL is required for the Gemini provider (e.g. a model listed in Google AI "
                                "Studio)", "configuration")
        if not api_key:
            raise ProviderError("AP_GEMINI_API_KEY is required for the Gemini provider", "configuration")
        self._errors, self._types = errors, types
        s = get_settings()
        self.client = genai.Client(api_key=api_key, http_options=types.HttpOptions(
            timeout=int(s.ai_timeout_seconds * 1000)))
        self.model = model

    async def structured(self, req: StructuredRequest) -> tuple[BaseModel, Usage]:
        import httpx

        err, types = self._errors, self._types
        try:
            resp = await self.client.aio.models.generate_content(
                model=self.model, contents=req.user,
                config=types.GenerateContentConfig(
                    system_instruction=req.system, max_output_tokens=req.max_tokens,
                    response_mime_type="application/json", response_json_schema=strict_json_schema(req.schema)))
        except err.ClientError as e:
            if e.code == 429:
                raise ProviderError("rate limited by provider", "rate_limited", True) from e
            if e.code in (401, 403):
                raise ProviderError("provider authentication failed", "authentication") from e
            raise ProviderError(f"provider rejected request ({e.code})", "bad_request") from e
        except err.ServerError as e:
            raise ProviderError(f"provider error {e.code}", "transient", True) from e
        except httpx.TimeoutException as e:
            raise ProviderError("provider timeout", "timeout", True) from e
        except httpx.TransportError as e:
            raise ProviderError("provider connection error", "transient", True) from e
        um = resp.usage_metadata
        usage = Usage(getattr(um, "prompt_token_count", 0) or 0, getattr(um, "candidates_token_count", 0) or 0)
        usage.cost_usd = _estimate(self.model, usage.input_tokens, usage.output_tokens)
        fb = resp.prompt_feedback
        if fb is not None and fb.block_reason is not None:
            raise ProviderError("model declined the request", "refusal")
        if not resp.candidates:
            raise ProviderError("provider returned no candidates", "provider_error")
        cand = resp.candidates[0]
        reason = getattr(cand.finish_reason, "name", str(cand.finish_reason or ""))
        if reason in _GEMINI_DECLINED:
            raise ProviderError("model declined the request", "refusal")
        if reason == "MAX_TOKENS":
            raise ProviderError("model output truncated (max_tokens)", "truncated")
        parts = (cand.content.parts if cand.content and cand.content.parts else []) or []
        text = "".join(p.text for p in parts if getattr(p, "text", None) and not getattr(p, "thought", False))
        return _validate(req.schema, text), usage


class DemoProvider:
    """Deterministic, offline provider for development and demonstrations. Results are produced by rules, never by
    a model, and every record it creates is labelled mode=demo_deterministic in the database and the UI."""

    name = "demo"
    model = "deterministic-rules-v1"
    mode = DEMO

    def __init__(self):
        self.handler: Callable[[StructuredRequest], BaseModel] | None = None

    async def structured(self, req: StructuredRequest, demo: Callable[[], BaseModel] | None = None) -> tuple[BaseModel, Usage]:
        if demo is None:
            raise ProviderError(f"no deterministic implementation for task {req.task}", "unsupported")
        out = demo()
        # Round-trip through JSON + schema validation exactly like live output.
        return _validate(req.schema, json.dumps(out.model_dump(mode="json"))), Usage(cost_source="none")


def build_provider():
    s = get_settings()
    key = lambda v: v.get_secret_value() if v else None  # noqa: E731
    if s.ai_provider == "anthropic":
        return AnthropicProvider(key(s.anthropic_api_key), s.ai_model)
    if s.ai_provider == "openai":
        return OpenAIProvider(key(s.openai_api_key), s.ai_model, None, "openai")
    if s.ai_provider == "openai_compatible":
        if not s.openai_base_url:
            raise ProviderError("AP_OPENAI_BASE_URL is required for openai_compatible", "configuration")
        return OpenAIProvider(key(s.openai_api_key), s.ai_model, s.openai_base_url, "openai_compatible")
    if s.ai_provider == "gemini":
        return GeminiProvider(key(s.gemini_api_key), s.ai_model)
    return DemoProvider()
