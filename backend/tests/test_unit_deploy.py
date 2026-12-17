"""Hosted-deployment pieces (no network): S3 object store, Gemini provider classification, settings guards,
database URL normalisation, and the in-process worker loop."""

from __future__ import annotations

import asyncio
import io
import types

import httpx
import pytest
from integration_core import PermanentError, RetryPolicy, SecurityViolation, TransientError, retry_async
from pydantic import BaseModel, ValidationError

from ap_agent import worker
from ap_agent.config import Settings, asyncpg_url
from ap_agent.services.ai.base import ProviderError, StructuredRequest

TENANT = "11111111-2222-3333-4444-555555555555"
STRONG = "x" * 48


# --- S3 object store (moto) ----------------------------------------------------------------------------------------
@pytest.fixture
def s3_store():
    boto3 = pytest.importorskip("boto3")
    from moto import mock_aws

    from ap_agent.adapters.s3_store import S3ObjectStore

    with mock_aws():
        client = boto3.client("s3", region_name="us-east-1", aws_access_key_id="test", aws_secret_access_key="test")
        client.create_bucket(Bucket="invoices")
        yield S3ObjectStore(bucket="invoices", endpoint_url=None, region="us-east-1", access_key_id="test",
                            secret_access_key="test", prefix="env1", client=client), client


def test_s3_put_open_delete_roundtrip(s3_store):
    store, client = s3_store
    key, size, sha = store.put(TENANT, io.BytesIO(b"%PDF-1.7 hello"), suffix=".pdf", max_bytes=1024)
    assert key.startswith(f"{TENANT}/") and key.endswith(".pdf") and size == 14
    import hashlib
    assert sha == hashlib.sha256(b"%PDF-1.7 hello").hexdigest()
    assert client.head_object(Bucket="invoices", Key=f"env1/{key}")["ContentLength"] == 14
    assert store.open(TENANT, key).read() == b"%PDF-1.7 hello"
    store.delete(TENANT, key)
    with pytest.raises(FileNotFoundError):
        store.open(TENANT, key)


def test_s3_rejects_other_tenant_and_bad_keys(s3_store):
    store, _ = s3_store
    key, _, _ = store.put(TENANT, io.BytesIO(b"data"), suffix=".png")
    other = "99999999-2222-3333-4444-555555555555"
    for bad_tenant, bad_key in [(other, key), (TENANT, f"{TENANT}/../x"), (TENANT, "x/y/z"), (TENANT, f"{TENANT}/")]:
        with pytest.raises(SecurityViolation):
            store.open(bad_tenant, bad_key)
    with pytest.raises(SecurityViolation):
        store.put(TENANT, io.BytesIO(b"x"), suffix=".PDF/../x")


def test_s3_enforces_size_limit(s3_store):
    store, client = s3_store
    with pytest.raises(SecurityViolation):
        store.put(TENANT, io.BytesIO(b"x" * 2048), suffix=".pdf", max_bytes=1024)
    assert client.list_objects_v2(Bucket="invoices").get("KeyCount", 0) == 0


# --- Gemini provider -----------------------------------------------------------------------------------------------
class _Out(BaseModel):
    x: str


class _FakeModels:
    def __init__(self, behaviour: str):
        self.behaviour, self.calls = behaviour, []

    async def generate_content(self, **kw):
        from google.genai import errors

        self.calls.append(kw)
        b = self.behaviour
        if b == "rate_limited":
            raise errors.ClientError(429, {"error": {"message": "quota", "status": "RESOURCE_EXHAUSTED"}})
        if b == "auth":
            raise errors.ClientError(403, {"error": {"message": "bad key", "status": "PERMISSION_DENIED"}})
        if b == "server":
            raise errors.ServerError(503, {"error": {"message": "unavailable", "status": "UNAVAILABLE"}})
        if b == "timeout":
            raise httpx.ReadTimeout("slow")
        usage = types.SimpleNamespace(prompt_token_count=12, candidates_token_count=4)
        if b == "prompt_blocked":
            return types.SimpleNamespace(prompt_feedback=types.SimpleNamespace(block_reason="SAFETY"), candidates=[],
                                         usage_metadata=usage)
        finish = {"ok": "STOP", "invalid": "STOP", "safety": "SAFETY", "truncated": "MAX_TOKENS"}[b]
        text = '{"x": "ok"}' if b == "ok" else '{"y": 1}' if b == "invalid" else ""
        parts = [types.SimpleNamespace(text="internal reasoning", thought=True),
                 types.SimpleNamespace(text=text, thought=None)]
        cand = types.SimpleNamespace(finish_reason=types.SimpleNamespace(name=finish),
                                     content=types.SimpleNamespace(parts=parts))
        return types.SimpleNamespace(prompt_feedback=None, candidates=[cand], usage_metadata=usage)


def _gemini(behaviour: str):
    from ap_agent.services.ai.providers import GeminiProvider

    p = GeminiProvider(api_key="test-dummy", model="gemini-test-model")
    fake = _FakeModels(behaviour)
    p.client = types.SimpleNamespace(aio=types.SimpleNamespace(models=fake))
    return p, fake


async def _gemini_with_retry(behaviour: str):
    p, fake = _gemini(behaviour)

    async def call():
        try:
            return await p.structured(StructuredRequest(task="t", system="s", user="u", schema=_Out, max_tokens=50))
        except ProviderError as e:
            raise (TransientError if e.retryable else PermanentError)(e.category) from e

    try:
        result, _ = await retry_async(call, RetryPolicy(max_attempts=3, base_delay=0.001, max_delay=0.002))
        return result, fake
    except Exception as e:  # noqa: BLE001
        return e, fake


async def test_gemini_valid_output_parses_and_skips_thought_parts():
    (out, usage), fake = await _gemini_with_retry("ok")
    assert out == _Out(x="ok") and (usage.input_tokens, usage.output_tokens) == (12, 4)
    kw = fake.calls[0]
    assert kw["model"] == "gemini-test-model" and kw["config"].response_mime_type == "application/json"
    assert kw["config"].system_instruction == "s" and kw["contents"] == "u"


@pytest.mark.parametrize("behaviour", ["safety", "prompt_blocked"])
async def test_gemini_policy_block_is_final_refusal(behaviour):
    err, fake = await _gemini_with_retry(behaviour)
    assert isinstance(err, PermanentError) and str(err) == "refusal" and len(fake.calls) == 1


@pytest.mark.parametrize("behaviour", ["rate_limited", "server", "timeout"])
async def test_gemini_technical_errors_retried_on_same_model(behaviour):
    err, fake = await _gemini_with_retry(behaviour)
    assert isinstance(err, TransientError) or getattr(err, "is_transient", False)
    assert len(fake.calls) == 3 and {c["model"] for c in fake.calls} == {"gemini-test-model"}


@pytest.mark.parametrize("behaviour,category", [("auth", "authentication"), ("truncated", "truncated")])
async def test_gemini_permanent_errors_not_retried(behaviour, category):
    err, fake = await _gemini_with_retry(behaviour)
    assert isinstance(err, PermanentError) and str(err) == category and len(fake.calls) == 1


async def test_gemini_schema_violation_is_rejected():
    p, _ = _gemini("invalid")
    with pytest.raises((ProviderError, ValidationError)):
        await p.structured(StructuredRequest(task="t", system="s", user="u", schema=_Out, max_tokens=50))


def test_gemini_requires_model_and_key():
    from ap_agent.services.ai.providers import GeminiProvider

    for key, model in [("k", None), (None, "m"), ("", "m")]:
        with pytest.raises(ProviderError) as e:
            GeminiProvider(api_key=key, model=model)
        assert e.value.category == "configuration"


# --- settings ------------------------------------------------------------------------------------------------------
def test_asyncpg_url_normalises_hosted_connection_strings():
    neon = "postgresql://ap_app:pw@ep-x-123.eu-central-1.aws.neon.tech/ap_agent?sslmode=require&channel_binding=require"
    assert asyncpg_url(neon) == "postgresql+asyncpg://ap_app:pw@ep-x-123.eu-central-1.aws.neon.tech/ap_agent?ssl=require"
    assert asyncpg_url("postgres://u:p@h/db").startswith("postgresql+asyncpg://u:p@h/db")
    local = "postgresql+asyncpg://ap_app:ap_app_dev@localhost:5432/ap_agent"
    assert asyncpg_url(local) == local


def _settings(**kw) -> Settings:
    return Settings(_env_file=None, **kw)


def test_demo_requires_real_secrets_but_allows_flagged_scan_bypass():
    with pytest.raises(ValidationError):
        _settings(environment="demo")  # dev JWT secret / no encryption keys
    s = _settings(environment="demo", jwt_secret=STRONG, encryption_keys="k", scan_unavailable_policy="allow_dev")
    assert s.scan_bypass_allowed and not s.is_dev


def test_production_still_refuses_scan_bypass():
    with pytest.raises(ValidationError):
        _settings(environment="production", jwt_secret=STRONG, encryption_keys="k", scan_unavailable_policy="allow_dev")
    s = _settings(environment="production", jwt_secret=STRONG, encryption_keys="k", scan_unavailable_policy="block")
    assert not s.scan_bypass_allowed


def test_s3_backend_requires_bucket_and_credentials_outside_dev():
    with pytest.raises(ValidationError):
        _settings(environment="demo", jwt_secret=STRONG, encryption_keys="k", storage_backend="s3", s3_bucket="b")
    _settings(environment="demo", jwt_secret=STRONG, encryption_keys="k", storage_backend="s3", s3_bucket="b",
              s3_access_key_id="a", s3_secret_access_key="s")


# --- in-process worker ---------------------------------------------------------------------------------------------
async def test_worker_loop_backs_off_when_idle_and_wakes_on_write(monkeypatch):
    calls: list[float] = []
    loop = asyncio.get_running_loop()

    async def fake_run_one():
        calls.append(loop.time())
        return False

    async def fake_sweep():
        return None

    monkeypatch.setattr(worker, "run_one", fake_run_one)
    monkeypatch.setattr(worker, "sweep", fake_sweep)
    monkeypatch.setattr(worker, "get_settings", lambda: types.SimpleNamespace(
        worker_poll_seconds=0.01, worker_idle_poll_seconds=0.2, worker_sweep_seconds=1000))
    monkeypatch.setattr(worker, "HOT_WINDOW_SECONDS", 0.0)
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_loop(stop))
    await asyncio.sleep(1.0)
    idle_calls = len(calls)
    # Back-off: 0.02, 0.04, 0.08, 0.16, then 0.2 s caps -> far fewer than the 100 a 10 ms poll would make.
    assert 3 <= idle_calls <= 12
    t0 = loop.time()
    worker.wake()
    await asyncio.sleep(0.05)
    assert any(t >= t0 for t in calls), "wake() should trigger an immediate poll"
    stop.set()
    await asyncio.wait_for(task, 2)
    assert worker._wake is None
    worker.wake()  # no-op once the loop has stopped


async def test_worker_loop_runs_back_to_back_while_busy(monkeypatch):
    remaining = [5]

    async def fake_run_one():
        remaining[0] -= 1
        return remaining[0] >= 0

    async def fake_sweep():
        return None

    monkeypatch.setattr(worker, "run_one", fake_run_one)
    monkeypatch.setattr(worker, "sweep", fake_sweep)
    monkeypatch.setattr(worker, "get_settings", lambda: types.SimpleNamespace(
        worker_poll_seconds=5, worker_idle_poll_seconds=5, worker_sweep_seconds=1000))
    stop = asyncio.Event()
    task = asyncio.create_task(worker.run_loop(stop))
    await asyncio.sleep(0.1)
    assert remaining[0] < 0  # all 5 tasks ran without waiting for the 5 s poll interval
    stop.set()
    await asyncio.wait_for(task, 2)


# --- readiness: the runtime role must be subject to row-level security ----------------------------------------------
@pytest.mark.parametrize("flags,expected", [((False, False), 200), ((True, False), 503), ((False, True), 503)])
async def test_readyz_fails_when_runtime_role_bypasses_rls(monkeypatch, flags, expected):
    import contextlib

    from ap_agent import main

    class _Conn:
        async def execute(self, *_a, **_k):
            return types.SimpleNamespace(one=lambda: flags)

    @contextlib.asynccontextmanager
    async def _connect():
        yield _Conn()

    monkeypatch.setattr(main, "engine", types.SimpleNamespace(connect=_connect))
    monkeypatch.setattr(main.settings, "redis_url", None)
    r = await main.readyz()
    assert r.status_code == expected
