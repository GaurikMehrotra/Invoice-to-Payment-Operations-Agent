"""Seed the clearly-labelled DEMO organization.

    python -m ap_agent.demo.seed                 # org, users, policies, master data (via integration_core import)
    python -m ap_agent.demo.seed --invoices all  # ... plus all 15 labelled invoice scenarios, processed
    python -m ap_agent.demo.seed --invoices three  # ... plus the three-invoice demo (A clean, B mismatch, C duplicate)

Demo users share one demo password printed at the end. They exist only in the demo organization (is_demo=true).
"""

from __future__ import annotations

import argparse
import asyncio
import secrets
import sys
import uuid
from decimal import Decimal

from integration_core import TenantContext, tenant_scope
from sqlalchemy import select

from ..adapters.credentials import store_credential
from ..db import SessionFactory, system_session, tenant_session
from ..models import (
    ApiToken, ApprovalPolicy, IntegrationConnection, Membership, Organization, Role, RolePermission, User,
    WebhookEndpoint,
)
from ..security.passwords import hash_password
from ..security.rbac import ROLE_INFO, ROLE_MATRIX
from ..security.tokens import new_opaque_token, token_hash
from ..services import intake, processing, procurement_sync
from . import dataset

DEMO_SLUG = "contoso-demo"
DEMO_PASSWORD = "Demo-Password-2026!"  # demo-only credential, documented in docs/operations/DEMO_WALKTHROUGH.md
USERS = [
    ("alice.clerk@demo.invoices.local", "Alice Clerk (demo)", ["ap_clerk"], None),
    ("bob.reviewer@demo.invoices.local", "Bob Reviewer (demo)", ["ap_reviewer"], None),
    ("carol.approver@demo.invoices.local", "Carol Approver (demo)", ["finance_approver"], Decimal("50000")),
    ("dan.approver@demo.invoices.local", "Dan Approver (demo)", ["finance_approver"], Decimal("250000")),
    ("erin.admin@demo.invoices.local", "Erin Admin (demo)", ["org_admin", "finance_admin"], Decimal("0")),
    ("frank.auditor@demo.invoices.local", "Frank Auditor (demo)", ["auditor"], None),
]


async def sync_roles() -> None:
    async with system_session() as s:
        for key, (name, desc) in ROLE_INFO.items():
            role = await s.get(Role, key)
            if not role:
                s.add(Role(key=key, name=name, description=desc))
            else:
                role.name, role.description = name, desc
        await s.flush()
        existing = {(r.role_key, r.permission) for r in (await s.execute(select(RolePermission))).scalars()}
        for key, perms in ROLE_MATRIX.items():
            for p in perms:
                if (key, p) not in existing:
                    s.add(RolePermission(role_key=key, permission=p))


async def seed_org() -> tuple[uuid.UUID, dict[str, uuid.UUID], dict]:
    out: dict = {}
    async with system_session() as s:
        org = (await s.execute(select(Organization).where(Organization.slug == DEMO_SLUG))).scalar_one_or_none()
        if org:
            users = {u.email: u.id for u in (await s.execute(select(User).where(
                User.email.in_([u[0] for u in USERS])))).scalars()}
            return org.id, users, {"existing": True}
        org = Organization(name="Contoso Manufacturing (DEMO)", slug=DEMO_SLUG, base_currency="USD", country="US",
                           settings={"finance_simulator": {"mode": "normal"}}, onboarding_completed=True, is_demo=True)
        s.add(org)
        users: dict[str, uuid.UUID] = {}
        for email, name, _, _ in USERS:
            u = (await s.execute(select(User).where(User.email == email))).scalar_one_or_none()
            if not u:
                u = User(email=email, full_name=name, password_hash=hash_password(DEMO_PASSWORD))
                s.add(u)
            await s.flush()
            users[email] = u.id
        org_id = org.id
    with tenant_scope(TenantContext(tenant_id=str(org_id), actor_id="demo-seed", actor_type="system")):
        async with tenant_session(org_id) as s:
            for email, _, roles, limit in USERS:
                s.add(Membership(org_id=org_id, user_id=users[email], roles=roles, approval_limit=limit,
                                 approval_limit_currency="USD" if limit is not None else None))
            s.add_all([
                ApprovalPolicy(org_id=org_id, name="Standard invoices", priority=10,
                               description="Up to 10,000 in any currency: one finance approver.",
                               conditions={"max_amount": "9999.99"}, required_approvals=1,
                               approver_roles=["finance_approver", "finance_admin"], expiry_hours=72),
                ApprovalPolicy(org_id=org_id, name="High-value invoices", priority=20,
                               description="10,000 and above: two different finance approvers.",
                               conditions={"min_amount": "10000"}, required_approvals=2,
                               approver_roles=["finance_approver", "finance_admin"], expiry_hours=120),
            ])
            raw = new_opaque_token("apmcp_")
            s.add(ApiToken(org_id=org_id, name="Demo MCP agent", principal_kind="agent", roles=["agent"],
                           token_prefix=raw[:12], token_hash=token_hash(raw)))
            out["mcp_token"] = raw
            hmac_secret = secrets.token_urlsafe(32)
            cred = await store_credential(s, org_id, "Demo webhook signing secret",
                                          {"kind": "hmac_secret", "secret": hmac_secret}, "demo-seed")
            ep = WebhookEndpoint(org_id=org_id, name="demo-scanner-gateway", credential_id=cred.id)
            s.add(ep)
            await s.flush()
            out["webhook"] = {"endpoint_id": str(ep.id), "secret": hmac_secret}
            conn = IntegrationConnection(org_id=org_id, name="Contoso ERP export (demo)", purpose="procurement",
                                         connector_type="csv", config={"delimiter": ","}, is_demo=True)
            s.add(conn)
            await s.flush()
            for entity, data in (("supplier", dataset.supplier_csv()), ("po_line", dataset.po_csv()),
                                 ("gr_line", dataset.gr_csv())):
                key = procurement_sync.put_export(org_id, data)
                run = await procurement_sync.run_import(s, conn, entity, key, "demo-seed")
                out[f"import_{entity}"] = {k: v for k, v in run.stats.items() if k != "issues"}
                if run.stats.get("issues"):
                    out[f"import_{entity}_issues"] = run.stats["issues"][:5]
    return org_id, users, out


async def seed_invoices(org_id: uuid.UUID, users: dict[str, uuid.UUID], keys: list[str]) -> list[tuple[str, str, str]]:
    clerk = users["alice.clerk@demo.invoices.local"]
    cache: dict[str, bytes] = {}
    results = []
    for sc in sorted((dataset.SCENARIO_BY_KEY[k] for k in keys), key=lambda x: x.order):
        data, name, mime = dataset.render(sc, cache)
        with tenant_scope(TenantContext(tenant_id=str(org_id), actor_id=str(clerk), actor_type="user")):
            async with tenant_session(org_id, clerk) as s:
                inv = await intake.ingest(s, org_id, data, name, mime, channel="upload", channel_ref=f"demo:{sc.key}",
                                          uploaded_by=clerk, uploaded_by_label="Alice Clerk (demo)", is_demo=True)
                inv_id, ref = inv.id, inv.reference
        state = await processing.run(org_id, inv_id)
        results.append((sc.key, ref, state))
    return results


async def main(argv: list[str]) -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--invoices", choices=["none", "three", "all"], default="none")
    args = ap.parse_args(argv)
    await sync_roles()
    org_id, users, out = await seed_org()
    print(f"Demo organization: {DEMO_SLUG} ({org_id})" + (" [already existed]" if out.get("existing") else ""))
    for k, v in out.items():
        if k != "existing":
            print(f"  {k}: {v}")
    if not out.get("existing"):
        print(f"Demo users (password for all: {DEMO_PASSWORD}):")
        for email, name, roles, limit in USERS:
            print(f"  {email:40} {','.join(roles):28} limit={limit}")
        print("The MCP token and webhook secret above are shown once; store them in your local .env if needed.")
    if args.invoices != "none":
        keys = dataset.THREE_INVOICE_DEMO if args.invoices == "three" else [s.key for s in dataset.SCENARIOS]
        for key, ref, state in await seed_invoices(org_id, users, keys):
            print(f"  {key:24} {ref:12} → {state}")
    from ..db import engine
    await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main(sys.argv[1:]))
