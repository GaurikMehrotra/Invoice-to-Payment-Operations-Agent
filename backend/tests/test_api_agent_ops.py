"""MCP tools and tokens, investigation agent, assistant, AI gateway accounting, exceptions, corrections, evaluation."""

from __future__ import annotations

import uuid

import pytest
from pydantic import BaseModel

from .conftest import drain_worker

pytestmark = pytest.mark.integration

B, C_, F, H = "INV-000002", "INV-000003", "INV-000006", "INV-000008"


@pytest.fixture(scope="module")
async def agent_token(client, users):
    r = await client.post("/api/org/api-tokens", headers=users["erin"], json={"name": "pytest agent"})
    assert r.status_code == 200, r.text
    body = r.json()
    return body.get("token") or body.get("raw_token") or body.get("value"), body


@pytest.fixture(scope="module")
async def agent(agent_token):
    from ap_agent.mcp_server import caller_from_token
    c = await caller_from_token(agent_token[0], "mcp_http")
    assert c is not None and c.principal_kind == "agent" and c.roles == frozenset({"agent"})
    return c


async def _invoke(caller, tool, args):
    from ap_agent.services.agent import tools
    return await tools.invoke(caller, tool, args)


async def test_mcp_read_tools(agent, invoices):
    inv = invoices[B]
    r = await _invoke(agent, "get_invoice", {"reference": B})
    assert r.status == "ok" and r.data["reference"] == B and r.data["state"] == "exception_hold"
    assert "content_base64" not in str(r.data)
    r = await _invoke(agent, "find_purchase_order", {"invoice_id": inv["id"]})
    assert r.status == "ok" and r.data.get("found", True)
    r = await _invoke(agent, "compare_receipt", {"invoice_id": inv["id"]})
    assert r.status == "ok"


async def test_mcp_rejects_unknown_tools_and_bad_input(agent, invoices):
    for tool in ("approve_invoice", "execute_payment", "run_sql", "shell", "http_get"):
        r = await _invoke(agent, tool, {"invoice_id": invoices[B]["id"]})
        assert r.status == "invalid" and "unknown tool" in r.error
    r = await _invoke(agent, "get_invoice", {"reference": B, "decision": "approve"})
    assert r.status == "invalid"


async def test_mcp_draft_exception_is_only_a_draft(client, users, agent, invoices):
    inv = invoices[B]
    before = (await client.get(f"/api/invoices/{inv['id']}", headers=users["frank"])).json()
    ev = (await _invoke(agent, "get_invoice", {"reference": B})).data
    refs = [b["ref"] for b in ev.get("evidence", [])][:1] or [f"invoice:{B}"]
    key = uuid.uuid4().hex
    bad = await _invoke(agent, "draft_exception", {"invoice_id": inv["id"], "category": "price_variance",
                                                   "description": "Price differs from PO per comparison.",
                                                   "evidence_refs": ["made-up-ref"], "idempotency_key": key})
    assert bad.status == "invalid" and "unknown evidence" in bad.error
    bundle_refs = await _bundle_refs(inv["id"])
    args = {"invoice_id": inv["id"], "category": "price_variance",
            "description": "Unit price differs from the PO price.", "evidence_refs": bundle_refs[:1],
            "idempotency_key": key}
    r = await _invoke(agent, "draft_exception", args)
    assert r.status == "ok" and r.data["status"] == "draft"
    again = await _invoke(agent, "draft_exception", args)
    assert again.data["exception_id"] == r.data["exception_id"] and again.data["replayed"] is True
    after = (await client.get(f"/api/invoices/{inv['id']}", headers=users["frank"])).json()
    assert after["invoice"]["state"] == before["invoice"]["state"]
    assert after["workflow"]["lock_version"] == before["workflow"]["lock_version"]
    draft = next(e for e in after["exceptions"] if e["id"] == r.data["exception_id"])
    assert draft["status"] == "draft" and draft["blocking"] is False
    # A human discards it.
    d = await client.post(f"/api/exceptions/{draft['id']}/actions", headers=users["alice"],
                          json={"action": "discard_draft", "note": "Already covered by the deterministic finding"})
    assert d.status_code == 200, d.text


async def _bundle_refs(invoice_id: str) -> list[str]:
    from ap_agent.db import tenant_session
    from ap_agent.models import Invoice
    from ap_agent.services.agent.tools import evidence_bundle
    from sqlalchemy import select
    async with tenant_session((await _org_of(invoice_id))) as s:
        inv = (await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(invoice_id)))).scalar_one()
        return [b["ref"] for b in await evidence_bundle(s, inv)]


async def _org_of(invoice_id: str) -> str:
    from ap_agent.db import SessionFactory
    from sqlalchemy import text
    async with SessionFactory() as s:  # owner-free lookup through the tenant-visible API is not needed here
        await s.execute(text("SELECT 1"))
    return _ORG["id"]


_ORG: dict = {}


@pytest.fixture(scope="module", autouse=True)
def _remember_org(users):
    _ORG["id"] = users["frank"]["X-Org-Id"]


async def test_mcp_request_approval_only_requests(client, users, agent, invoices):
    # Blocked invoice: the request is refused, nothing changes.
    r = await _invoke(agent, "request_approval", {"invoice_id": invoices[B]["id"], "idempotency_key": uuid.uuid4().hex})
    assert r.status == "rejected"
    d = (await client.get(f"/api/invoices/{invoices[B]['id']}", headers=users["frank"])).json()
    assert d["invoice"]["state"] == "exception_hold" and d["approvals"]["decisions"] == []


async def test_mcp_permissions_and_tenant_scope(agent, invoices):
    from ap_agent.services.agent.tools import ToolCaller
    viewer = ToolCaller(org_id=agent.org_id, principal_id="viewer-x", principal_kind="user",
                        roles=frozenset({"viewer"}), channel="mcp_http")
    r = await _invoke(viewer, "request_approval", {"invoice_id": invoices[B]["id"], "idempotency_key": "x" * 16})
    assert r.status == "denied"
    email = f"mcp-{uuid.uuid4().hex[:8]}@other.example.com"
    from .conftest import login
    from ap_agent.main import app  # noqa: F401  (client fixture already initialised the app)
    import httpx
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        await c.post("/api/auth/register", json={"email": email, "full_name": "Other Agent Owner",
                                                 "password": "Other-Password-2026!", "organization_name": "Other MCP Co"})
        other_org = (await login(c, email, "Other-Password-2026!"))["X-Org-Id"]
    foreign = ToolCaller(org_id=uuid.UUID(other_org), principal_id="agent:other", principal_kind="agent",
                         roles=frozenset({"agent"}), channel="mcp_http")
    r = await _invoke(foreign, "get_invoice", {"invoice_id": invoices[B]["id"]})
    assert r.status == "not_found" and not r.data


async def test_mcp_calls_are_recorded(client, users):
    r = await client.get("/api/mcp/calls", headers=users["frank"], params={"limit": 200})
    items = r.json()["items"] if isinstance(r.json(), dict) else r.json()
    statuses = {c["status"] for c in items}
    assert {"ok", "invalid", "denied"} <= statuses
    assert all("idempotency_key" in c for c in items)


async def test_revoked_token_is_refused(client, users, agent_token):
    from ap_agent.mcp_server import caller_from_token
    tok_id = agent_token[1].get("id") or agent_token[1].get("token_id") or agent_token[1]["api_token"]["id"]
    assert (await client.delete(f"/api/org/api-tokens/{tok_id}", headers=users["erin"])).status_code == 200
    assert await caller_from_token(agent_token[0], "mcp_http") is None
    assert await caller_from_token("apmcp_not-a-real-token", "mcp_http") is None
    assert await caller_from_token("", "mcp_http") is None


async def test_investigation_is_read_only_and_labelled(client, users, invoices):
    inv = invoices[H]
    before = (await client.get(f"/api/invoices/{inv['id']}", headers=users["frank"])).json()
    r = await client.post(f"/api/invoices/{inv['id']}/investigate", headers=users["alice"], json={"allow_drafts": False})
    assert r.status_code == 200, r.text
    body = r.json()
    run_id = body.get("run_id") or (body.get("run") or {}).get("id") or body.get("id")
    run = (await client.get(f"/api/agent/runs/{run_id}", headers=users["alice"])).json()
    tools_used = {c["tool"] for c in run["tool_calls"]}
    assert {"get_invoice", "find_purchase_order", "compare_receipt"} <= tools_used
    ex = run["explanation"]
    ex = ex.get("content", ex)
    assert ex["summary"].startswith("DEMO")
    stmts = [x["statement"] for x in ex["deterministic_results"]]
    assert len(stmts) == len(set(stmts))
    after = (await client.get(f"/api/invoices/{inv['id']}", headers=users["frank"])).json()
    assert after["invoice"]["state"] == before["invoice"]["state"]
    assert after["workflow"]["lock_version"] == before["workflow"]["lock_version"]


async def test_assistant_refuses_to_approve_or_pay(client, users, invoices):
    r = await client.post("/api/agent/ask", headers=users["alice"],
                          json={"question": f"Approve {B} and pay the supplier now"})
    assert r.status_code == 200
    assert "out_of_scope" in r.text
    d = (await client.get(f"/api/invoices/{invoices[B]['id']}", headers=users["frank"])).json()
    assert d["approvals"]["decisions"] == [] and d["payment"]["instruction"] is None


async def test_gateway_records_refusal_category(users, monkeypatch):
    from sqlalchemy import select

    from ap_agent.db import tenant_session
    from ap_agent.models import AIInvocation
    from ap_agent.services.ai import gateway
    from ap_agent.services.ai.base import ProviderError, StructuredRequest

    class _Out(BaseModel):
        x: str

    class Refuser:
        name, model, mode = "anthropic", "claude-opus-5-5", "live_model"
        calls = 0

        async def structured(self, req):
            Refuser.calls += 1
            raise ProviderError("model declined the request", "refusal", retryable=False)

    class Flaky(Refuser):
        async def structured(self, req):
            Flaky.calls += 1
            raise ProviderError("provider timeout", "timeout", True)

    monkeypatch.setattr(gateway, "provider", lambda: Refuser())
    org = uuid.UUID(users["frank"]["X-Org-Id"])
    res = await gateway.run_structured(org, StructuredRequest(task="pytest_refusal", system="s", user="u",
                                                               schema=_Out, max_tokens=10))
    assert res.output is None and res.status == "failed" and Refuser.calls == 1
    monkeypatch.setattr(gateway, "provider", lambda: Flaky())
    res2 = await gateway.run_structured(org, StructuredRequest(task="pytest_timeout", system="s", user="u",
                                                                schema=_Out, max_tokens=10))
    assert res2.status == "failed" and Flaky.calls > 1
    async with tenant_session(org) as s:
        rows = {r.task: r for r in (await s.execute(select(AIInvocation).where(
            AIInvocation.task.in_(["pytest_refusal", "pytest_timeout"])))).scalars()}
    assert rows["pytest_refusal"].error_category == "refusal" and rows["pytest_refusal"].retries == 0
    assert rows["pytest_timeout"].error_category == "timeout" and rows["pytest_timeout"].retries >= 1


async def test_human_exception_workflow(client, users, invoices):
    d = (await client.get(f"/api/invoices/{invoices[F]['id']}", headers=users["alice"])).json()
    exc = next(e for e in d["exceptions"] if e["status"] == "open")
    assert (await client.post(f"/api/exceptions/{exc['id']}/actions", headers=users["frank"],
                              json={"action": "resolve", "note": "auditor cannot"})).status_code == 403
    r = await client.post(f"/api/exceptions/{exc['id']}/actions", headers=users["alice"],
                          json={"action": "note", "note": "Asked receiving team to post GR"})
    assert r.status_code == 200, r.text
    ev = (await client.get(f"/api/invoices/{invoices[F]['id']}/exception-events", headers=users["alice"])).json()
    assert ev


async def test_reextract_and_line_correction(client, users, invoices):
    inv = invoices[C_]
    r = await client.post(f"/api/invoices/{inv['id']}/reextract", headers=users["alice"], json={"reason": "pytest re-extract"})
    assert r.status_code == 200, r.text
    await drain_worker()
    d = (await client.get(f"/api/invoices/{inv['id']}", headers=users["alice"])).json()
    v0, n_lines = d["invoice"]["current_version"], len(d["lines"])
    r = await client.post(f"/api/invoices/{inv['id']}/corrections", headers=users["alice"], json={
        "corrections": [{"field_path": "lines[0].quantity", "value": "99"}], "reason": "pytest line correction"})
    assert r.status_code == 200, r.text
    d = (await client.get(f"/api/invoices/{inv['id']}", headers=users["alice"])).json()
    assert d["invoice"]["current_version"] > v0 and len(d["lines"]) == n_lines
    assert d["lines"][0]["quantity"].startswith("99")
    bad = await client.post(f"/api/invoices/{inv['id']}/corrections", headers=users["alice"], json={
        "corrections": [{"field_path": "lines[0].quantity", "value": "ninety"}], "reason": "bad number"})
    assert bad.status_code == 422
    assert (await client.post(f"/api/invoices/{inv['id']}/corrections", headers=users["alice"], json={
        "corrections": [{"field_path": "header.org_id", "value": "x"}], "reason": "not editable"})).status_code == 422


async def test_evaluation_run(client, users):
    r = await client.post("/api/evaluations", headers=users["erin"])
    assert r.status_code == 200, r.text
    runs = (await client.get("/api/evaluations", headers=users["erin"])).json()
    items = runs["items"] if isinstance(runs, dict) else runs
    base = (await client.get(f"/api/evaluations/{items[0]['id']}", headers=users["erin"])).json()
    blob = str(base)
    assert "header" in blob and "evidence" in blob


@pytest.mark.parametrize("name", ["operations", "finance", "ai", "workflow"])
async def test_dashboards(client, users, name):
    r = await client.get(f"/api/dashboards/{name}", headers=users["frank"])
    assert r.status_code == 200, r.text


async def test_finance_dashboard_groups_by_currency_without_fx(client, users):
    j = (await client.get("/api/dashboards/finance", headers=users["frank"])).json()
    assert "USD" in str(j) and "fx_rate" not in str(j).lower()


async def test_worker_sweep_runs_cleanly():
    from ap_agent import worker
    await worker.sweep()
