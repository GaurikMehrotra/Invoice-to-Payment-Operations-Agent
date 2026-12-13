"""Test configuration.

Integration tests run against a dedicated database (default `ap_agent_test`, never the development database). The
session fixture wipes it, migrates it and seeds the labelled demo organization with all 15 scenarios, then tests drive
the FastAPI app in-process (httpx ASGITransport) and run queued worker tasks explicitly.

One-time setup (local PostgreSQL superuser):  CREATE DATABASE ap_agent_test OWNER ap_owner;
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
TEST_ENV = {
    "AP_ENVIRONMENT": "development",
    "AP_DATABASE_URL": os.environ.get(
        "AP_TEST_DATABASE_URL", "postgresql+asyncpg://ap_app:ap_app_dev@localhost:5432/ap_agent_test"),
    "AP_MIGRATION_DATABASE_URL": os.environ.get(
        "AP_TEST_MIGRATION_DATABASE_URL", "postgresql+asyncpg://ap_owner:ap_owner_dev@localhost:5432/ap_agent_test"),
    "AP_REDIS_URL": os.environ.get("AP_TEST_REDIS_URL", "redis://localhost:6379/15"),
    "AP_STORAGE_ROOT": str(BACKEND / "var/test/objects"),
    "AP_MAILBOX_ROOT": str(BACKEND / "var/test/mailbox"),
    "AP_AI_PROVIDER": "demo",
    "AP_SCANNER": "none",
    "AP_SCAN_UNAVAILABLE_POLICY": "allow_dev",
}
assert "ap_agent_test" in TEST_ENV["AP_DATABASE_URL"] or os.environ.get("AP_TEST_ALLOW_OTHER_DB"), \
    "refusing to run tests against a database not named ap_agent_test"
os.environ.update(TEST_ENV)  # must happen before ap_agent is imported (settings are cached at import)

PASSWORD = "Demo-Password-2026!"


def _run(*args: str) -> None:
    r = subprocess.run([sys.executable, *args], cwd=BACKEND, env={**os.environ, **TEST_ENV},
                       capture_output=True, text=True, timeout=600)
    if r.returncode != 0:
        raise RuntimeError(f"{' '.join(args)} failed:\n{r.stdout[-2000:]}\n{r.stderr[-4000:]}")


@pytest.fixture(scope="session")
def seeded_database():
    _run("-m", "ap_agent.demo.reset", "--yes")
    _run("-m", "alembic", "upgrade", "head")
    _run("-m", "ap_agent.demo.seed", "--invoices", "all")
    yield


@pytest.fixture(scope="session")
async def client(seeded_database):
    import httpx
    from ap_agent.main import app

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", timeout=120) as c:
        yield c
    from ap_agent.db import engine
    await engine.dispose()


async def login(client, email: str, password: str = PASSWORD, org_id: str | None = None) -> dict:
    r = await client.post("/api/auth/login", json={"email": email, "password": password})
    assert r.status_code == 200, r.text
    tok = r.json()["access_token"]
    me = (await client.get("/api/auth/me", headers={"Authorization": f"Bearer {tok}"})).json()
    org = org_id or me["organizations"][0]["org_id"]
    return {"Authorization": f"Bearer {tok}", "X-Org-Id": org}


@pytest.fixture(scope="session")
async def users(client) -> dict[str, dict]:
    out = {}
    for who in ["alice.clerk", "bob.reviewer", "carol.approver", "dan.approver", "erin.admin", "frank.auditor"]:
        out[who.split(".")[0]] = await login(client, f"{who}@demo.invoices.local")
    return out


@pytest.fixture(scope="session")
async def invoices(client, users) -> dict[str, dict]:
    """Seeded invoices keyed by reference (INV-000001 = scenario A ... INV-000015 = O)."""
    r = await client.get("/api/invoices", headers=users["frank"], params={"limit": 100})
    assert r.status_code == 200, r.text
    return {i["reference"]: i for i in r.json()["items"]}


async def drain_worker(max_tasks: int = 200) -> int:
    from ap_agent import worker
    n = 0
    while n < max_tasks and await worker.run_one():
        n += 1
    return n
