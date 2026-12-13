"""Auth, tenant isolation (application + PostgreSQL RLS), RBAC, error envelope and correlation ids."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import func, select, text

from .conftest import login

pytestmark = pytest.mark.integration


async def test_health_and_readiness(client):
    assert (await client.get("/healthz")).status_code == 200
    r = await client.get("/readyz")
    assert r.status_code == 200 and r.json()["database"] == "ok" and r.json()["integration_core_api"] == "1"


async def test_login_failure_uses_error_envelope_and_correlation_id(client):
    r = await client.post("/api/auth/login", json={"email": "nobody@demo.invoices.local", "password": "wrong-password"})
    assert r.status_code == 401
    err = r.json()["error"]
    assert err["code"] == "unauthenticated" and err["correlation_id"] == r.headers["x-correlation-id"]
    r = await client.post("/api/auth/login", json={"email": "alice.clerk@demo.invoices.local", "password": "nope-nope-1"})
    assert r.status_code == 401


async def test_incoming_correlation_id_is_echoed_and_invalid_one_replaced(client, users):
    r = await client.get("/api/auth/me", headers={**users["alice"], "X-Correlation-Id": "abc123def456"})
    assert r.headers["x-correlation-id"] == "abc123def456"
    r = await client.get("/api/auth/me", headers={**users["alice"], "X-Correlation-Id": "bad id\nwith newline"})
    assert r.headers["x-correlation-id"] != "bad id\nwith newline"


async def test_unauthenticated_and_bad_tokens_rejected(client):
    assert (await client.get("/api/invoices")).status_code == 401
    assert (await client.get("/api/invoices", headers={"Authorization": "Bearer not-a-jwt"})).status_code == 401


async def test_refresh_token_rotation(client):
    r = await client.post("/api/auth/login", json={"email": "bob.reviewer@demo.invoices.local",
                                                   "password": "Demo-Password-2026!"})
    rt = r.json()["refresh_token"]
    r1 = await client.post("/api/auth/refresh", json={"refresh_token": rt})
    assert r1.status_code == 200 and r1.json()["refresh_token"] != rt
    assert (await client.post("/api/auth/refresh", json={"refresh_token": rt})).status_code == 401  # single use
    assert (await client.post("/api/auth/refresh", json={"refresh_token": r1.json()["refresh_token"]})).status_code == 200


async def test_logout_revokes_session(client):
    h = await login(client, "frank.auditor@demo.invoices.local")
    assert (await client.post("/api/auth/logout", headers=h)).status_code == 200
    assert (await client.get("/api/auth/me", headers=h)).status_code == 401


@pytest.mark.parametrize("who,path,expected", [
    ("alice", "/api/audit/events", 403), ("frank", "/api/audit/events", 200),
    ("alice", "/api/org/api-tokens", 403), ("erin", "/api/org/api-tokens", 200),
    ("carol", "/api/credentials", 403), ("alice", "/api/evaluations", 200),
    ("frank", "/api/finance-simulator/config", 200), ("alice", "/api/org/policies", 403),
])
async def test_rbac_read_matrix(client, users, who, path, expected):
    assert (await client.get(path, headers=users[who])).status_code == expected


async def test_clerk_cannot_run_evaluation(client, users):
    assert (await client.post("/api/evaluations", headers=users["alice"])).status_code == 403


async def test_viewer_roles_cannot_mutate(client, users, invoices):
    inv = invoices["INV-000002"]["id"]
    r = await client.post(f"/api/invoices/{inv}/cancel", headers=users["frank"], json={"reason": "auditor try"})
    assert r.status_code == 403
    r = await client.post(f"/api/invoices/{inv}/cancel", headers=users["alice"], json={"reason": "clerk try"})
    assert r.status_code == 403  # clerks cannot cancel; reviewers can


@pytest.fixture(scope="module")
async def other_tenant(client):
    email = f"owner-{uuid.uuid4().hex[:8]}@other.example.com"
    r = await client.post("/api/auth/register", json={"email": email, "full_name": "Other Owner",
                                                      "password": "Other-Password-2026!",
                                                      "organization_name": "Other Tenant Ltd"})
    assert r.status_code in (200, 201), r.text
    return await login(client, email, "Other-Password-2026!")


async def test_new_tenant_sees_no_demo_data(client, other_tenant):
    r = await client.get("/api/invoices", headers=other_tenant)
    assert r.status_code == 200 and r.json()["total"] == 0
    assert (await client.get("/api/suppliers", headers=other_tenant)).json() in ([], {"items": [], "total": 0}) or \
        len((await client.get("/api/suppliers", headers=other_tenant)).json().get("items", [])) == 0


async def test_cross_tenant_access_denied(client, other_tenant, users, invoices):
    demo_org = users["alice"]["X-Org-Id"]
    inv_id = invoices["INV-000001"]["id"]
    # Claiming membership of an org you do not belong to.
    r = await client.get("/api/invoices", headers={**other_tenant, "X-Org-Id": demo_org})
    assert r.status_code == 403
    # Addressing another tenant's object from your own org.
    assert (await client.get(f"/api/invoices/{inv_id}", headers=other_tenant)).status_code == 404
    r = await client.post(f"/api/invoices/{inv_id}/request-approval", headers=other_tenant, json={})
    assert r.status_code in (403, 404)


async def test_row_level_security_enforced_in_database(client, other_tenant, invoices):
    from ap_agent.db import SessionFactory, system_session, tenant_session
    from ap_agent.models import Invoice
    from ap_agent.models.ops import AuditEventRow as AuditEvent

    demo_ids = [uuid.UUID(i["id"]) for i in invoices.values()]
    async with tenant_session(other_tenant["X-Org-Id"]) as s:
        n = (await s.execute(select(func.count()).select_from(Invoice).where(Invoice.id.in_(demo_ids)))).scalar_one()
        assert n == 0
    async with system_session() as s:  # no tenant bound: tenant tables are invisible
        assert (await s.execute(select(func.count()).select_from(Invoice))).scalar_one() == 0
        assert (await s.execute(select(func.count()).select_from(AuditEvent))).scalar_one() == 0
    async with SessionFactory() as s:  # the runtime role cannot bypass RLS
        row = (await s.execute(text("SELECT rolbypassrls, rolsuper FROM pg_roles WHERE rolname = current_user"))).one()
        assert row == (False, False)


async def test_admin_cannot_widen_own_authority(client, users):
    """org_admin + finance_admin Erin has approval limit 0: she must not be able to raise it or grant herself roles."""
    members = (await client.get("/api/org/users", headers=users["erin"])).json()
    me = next(m for m in members if m["email"].startswith("erin."))
    for body in ({"approval_limit": "1000000"}, {"roles": me["roles"] + ["finance_approver"]},
                 {"approval_limit_currency": "EUR"}):
        r = await client.patch(f"/api/org/users/{me['membership_id']}", headers=users["erin"], json=body)
        assert r.status_code == 409 or r.status_code == 422 or r.status_code == 403, (body, r.text)
    after = next(m for m in (await client.get("/api/org/users", headers=users["erin"])).json()
                 if m["email"].startswith("erin."))
    assert after["roles"] == me["roles"] and after["approval_limit"] == me["approval_limit"]


async def test_service_roles_not_assignable_to_people(client, users):
    members = (await client.get("/api/org/users", headers=users["erin"])).json()
    alice = next(m for m in members if m["email"].startswith("alice."))
    for role in ("agent", "connector", "worker"):
        r = await client.patch(f"/api/org/users/{alice['membership_id']}", headers=users["erin"],
                               json={"roles": ["ap_clerk", role]})
        assert r.status_code == 422, r.text
