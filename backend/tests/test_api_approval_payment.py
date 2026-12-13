"""Human approval with separation of duties, version binding, simulated payment and immutability guarantees."""

from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from .conftest import drain_worker, login

pytestmark = pytest.mark.integration

A, B, N = "INV-000001", "INV-000002", "INV-000014"


async def _detail(client, h, inv_id):
    return (await client.get(f"/api/invoices/{inv_id}", headers=h)).json()


async def _pending_request(client, h, inv_id) -> dict:
    reqs = (await _detail(client, h, inv_id))["approvals"]["requests"]
    return next(r for r in reqs if r["status"] == "pending")


async def _decide(client, h, req_id, decision="approve", **kw):
    return await client.post(f"/api/approvals/{req_id}/decisions", headers=h,
                             json={"decision": decision, "comment": kw.get("comment", "checked against PO and GR"),
                                   **({"reason_code": kw["reason_code"]} if "reason_code" in kw else {})})


async def _set(model, where, **values):
    from ap_agent.db import tenant_session
    async with tenant_session(where.pop("org")) as s:
        await s.execute(update(model).where(*[getattr(model, k) == v for k, v in where.items()]).values(**values))


async def test_policy_selected_by_amount(client, users, invoices):
    req = await _pending_request(client, users["carol"], invoices[A]["id"])
    assert req["required_approvals"] == 1 and Decimal(req["amount"]) < Decimal("10000")
    assert set(req["approver_roles"]) == {"finance_approver", "finance_admin"}
    assert req["invoice_version"] == invoices[A]["current_version"]


@pytest.mark.parametrize("who,status", [("alice", 403), ("bob", 403), ("frank", 403), ("erin", 403)])
async def test_non_approvers_and_admin_without_limit_refused(client, users, invoices, who, status):
    req = await _pending_request(client, users["carol"], invoices[A]["id"])
    r = await _decide(client, users[who], req["id"])
    assert r.status_code == status, r.text


async def test_agent_api_token_cannot_use_rest_approval(client, users, invoices):
    tok = (await client.post("/api/org/api-tokens", headers=users["erin"], json={"name": "test agent"})).json()
    raw = tok.get("token") or tok.get("raw_token") or tok.get("value")
    assert raw and raw.startswith("apmcp_")
    req = await _pending_request(client, users["carol"], invoices[A]["id"])
    r = await client.post(f"/api/approvals/{req['id']}/decisions",
                          headers={"Authorization": f"Bearer {raw}", "X-Org-Id": users["carol"]["X-Org-Id"]},
                          json={"decision": "approve", "comment": "agent"})
    assert r.status_code in (401, 403)


async def test_uploader_cannot_approve(client, users, invoices):
    from ap_agent.models import Invoice
    org = users["carol"]["X-Org-Id"]
    inv_id = uuid.UUID(invoices[N]["id"])
    me = (await client.get("/api/auth/me", headers=users["carol"])).json()
    carol_id = uuid.UUID(me.get("id") or me["user"]["id"])
    async with __import__("ap_agent.db", fromlist=["tenant_session"]).tenant_session(org) as s:
        original = (await s.execute(select(Invoice.uploaded_by).where(Invoice.id == inv_id))).scalar_one()
    await _set(Invoice, {"org": org, "id": inv_id}, uploaded_by=carol_id)
    try:
        req = await _pending_request(client, users["carol"], invoices[N]["id"])
        r = await _decide(client, users["carol"], req["id"])
        assert r.status_code == 403 and "uploader" in r.text
        detail = (await client.get(f"/api/approvals/{req['id']}", headers=users["carol"])).json()
        assert detail["can_decide"] is False and "you uploaded this invoice" in detail["decision_blockers"]
    finally:
        await _set(Invoice, {"org": org, "id": inv_id}, uploaded_by=original)


async def test_requester_cannot_approve(client, users, invoices):
    from ap_agent.models import ApprovalRequest
    org = users["carol"]["X-Org-Id"]
    req = await _pending_request(client, users["carol"], invoices[N]["id"])
    me = (await client.get("/api/auth/me", headers=users["carol"])).json()
    carol_id = me.get("id") or me["user"]["id"]
    rid = uuid.UUID(req["id"])
    await _set(ApprovalRequest, {"org": org, "id": rid}, requested_by_id=carol_id, requested_by_type="user")
    try:
        r = await _decide(client, users["carol"], req["id"])
        assert r.status_code == 403 and "requester" in r.text
    finally:
        await _set(ApprovalRequest, {"org": org, "id": rid}, requested_by_id=req["requested_by_id"],
                   requested_by_type=req["requested_by_type"])


async def test_reject_requires_reason_code(client, users, invoices):
    req = await _pending_request(client, users["carol"], invoices[N]["id"])
    r = await _decide(client, users["carol"], req["id"], decision="reject", comment="no reason code")
    assert r.status_code == 422


async def test_blocking_exception_prevents_approval_request(client, users, invoices):
    r = await client.post(f"/api/invoices/{invoices[B]['id']}/request-approval", headers=users["alice"], json={})
    assert r.status_code == 409, r.text


async def test_approval_then_simulated_payment(client, users, invoices):
    inv_id = invoices[A]["id"]
    req = await _pending_request(client, users["carol"], inv_id)
    r = await _decide(client, users["carol"], req["id"])
    assert r.status_code == 200, r.text
    d = await _detail(client, users["carol"], inv_id)
    assert d["invoice"]["state"] == "approved"
    # Second approval by the same person, and any further decision, are refused.
    assert (await _decide(client, users["carol"], req["id"])).status_code == 409
    assert (await _decide(client, users["dan"], req["id"])).status_code == 409
    await drain_worker()
    d = await _detail(client, users["carol"], inv_id)
    assert d["invoice"]["state"] == "completed"
    pi = d["payment"]["instruction"]
    assert pi["simulated"] is True and pi["status"] in ("submitted", "confirmed", "completed")
    assert pi["amount"] == d["invoice"]["grand_total"] and isinstance(pi["amount"], str)
    assert d["payment"]["notice"] == "SIMULATED PAYMENT — NO MONEY TRANSFERRED"
    assert str(pi["external_ref"]).startswith("SIM-")
    assert pi["invoice_version"] == req["invoice_version"]
    ledger = (await client.get("/api/finance-simulator/ledger", headers=users["carol"])).json()
    items = ledger["items"] if isinstance(ledger, dict) else ledger
    assert sum(1 for e in items if e.get("external_ref") == pi["external_ref"] or e.get("reference") == pi["external_ref"]) <= 1


async def test_payment_instruction_database_guarantees(client, users, invoices):
    from ap_agent.db import tenant_session
    from ap_agent.models import PaymentInstruction
    org = users["carol"]["X-Org-Id"]
    async with tenant_session(org) as s:
        pi = (await s.execute(select(PaymentInstruction).where(
            PaymentInstruction.invoice_id == uuid.UUID(invoices[A]["id"])))).scalar_one()
        pi_id, amount = pi.id, pi.amount
    for values in ({"amount": amount + 1}, {"simulated": False}, {"beneficiary_ref": "attacker"}):
        with pytest.raises(DBAPIError):
            async with tenant_session(org) as s:
                await s.execute(update(PaymentInstruction).where(PaymentInstruction.id == pi_id).values(**values))
    with pytest.raises(IntegrityError):  # one instruction per invoice, unique idempotency key
        async with tenant_session(org) as s:
            await s.execute(text(
                "INSERT INTO payment_instructions SELECT (jsonb_populate_record(NULL::payment_instructions, "
                "to_jsonb(p) || jsonb_build_object('id', gen_random_uuid(), 'reference', 'PAY-DUP'))).* "
                "FROM payment_instructions p WHERE p.id = :id"), {"id": pi_id})


async def test_payment_retry_requires_permission(client, users, invoices):
    d = await _detail(client, users["carol"], invoices[A]["id"])
    pid = d["payment"]["instruction"]["id"]
    assert (await client.post(f"/api/payments/{pid}/retry", headers=users["alice"], json={})).status_code == 403


async def test_correction_invalidates_pending_approval(client, users, invoices):
    inv_id = invoices[N]["id"]
    old = await _pending_request(client, users["alice"], inv_id)
    before = (await _detail(client, users["alice"], inv_id))["invoice"]
    r = await client.post(f"/api/invoices/{inv_id}/corrections", headers=users["alice"], json={
        "corrections": [{"field_path": "header.supplier_name", "value": "Northwind Office Products"}],
        "reason": "OCR read only part of the letterhead"})
    assert r.status_code == 200, r.text
    assert r.json()["version"] > before["current_version"]
    old_now = (await client.get(f"/api/approvals/{old['id']}", headers=users["carol"])).json()
    assert old_now["status"] == "invalidated" and old_now["invalidated_reason"]
    assert (await _decide(client, users["carol"], old["id"])).status_code == 409
    after = await _detail(client, users["alice"], inv_id)
    for rq in after["approvals"]["requests"]:
        if rq["status"] == "pending":
            assert rq["invoice_version"] == after["invoice"]["current_version"]


async def test_append_only_tables_are_immutable(client, users):
    from ap_agent.db import tenant_session
    org = users["carol"]["X-Org-Id"]
    for table in ("audit_events", "workflow_events", "approval_decisions", "invoice_versions"):
        for stmt in (f"UPDATE {table} SET org_id = org_id", f"DELETE FROM {table}"):
            with pytest.raises(DBAPIError):
                async with tenant_session(org) as s:
                    await s.execute(text(stmt))


async def test_audit_chain_verifies(client, users):
    r = await client.get("/api/audit/verify", headers=users["frank"])
    assert r.status_code == 200 and r.json()["valid"] is True
    ev = (await client.get("/api/audit/events", headers=users["frank"], params={"limit": 200})).json()
    items = ev["items"] if isinstance(ev, dict) else ev
    kinds = {e.get("action") or e.get("event_type") for e in items}
    assert "approval.approve" in kinds
