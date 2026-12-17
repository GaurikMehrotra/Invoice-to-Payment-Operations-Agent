"""Start-up setup for hosts without a shell (e.g. Render's free web service). Runs before the API starts.

* If AP_MIGRATION_DATABASE_URL is set, apply migrations as the owner role (`alembic upgrade head`; a no-op when the
  schema is current). The API itself still connects only as the runtime role (AP_DATABASE_URL).
* If AP_BOOTSTRAP_SEED is "three" or "all", create the labelled demo organization and its invoices, but only when
  that organization does not exist yet, so restarts never duplicate demo data.

    python -m ap_agent.bootstrap
"""

from __future__ import annotations

import asyncio
import os
import subprocess
import sys
from pathlib import Path


async def _seed(mode: str) -> None:
    from .db import engine
    from .demo import dataset
    from .demo import seed as demo

    try:
        await demo.sync_roles()
        org_id, users, out = await demo.seed_org()
        if out.get("existing"):
            print(f"bootstrap: demo organization {demo.DEMO_SLUG} already exists; not seeding again", flush=True)
            return
        print(f"bootstrap: created demo organization {demo.DEMO_SLUG}", flush=True)
        for email, _name, roles, _limit in demo.USERS:
            print(f"  demo user {email} ({','.join(roles)})", flush=True)
        print("  demo password: see docs/operations/DEMO_WALKTHROUGH.md", flush=True)
        keys = dataset.THREE_INVOICE_DEMO if mode == "three" else [s.key for s in dataset.SCENARIOS]
        for key, ref, state in await demo.seed_invoices(org_id, users, keys):
            print(f"  {key:24} {ref:12} -> {state}", flush=True)
    finally:
        await engine.dispose()


def main() -> None:
    if os.environ.get("AP_MIGRATION_DATABASE_URL"):
        print("bootstrap: applying migrations", flush=True)
        subprocess.run([sys.executable, "-m", "alembic", "upgrade", "head"], check=True,
                       cwd=Path(__file__).resolve().parent.parent)
    from .config import get_settings

    mode = get_settings().bootstrap_seed
    if mode != "none":
        asyncio.run(_seed(mode))


if __name__ == "__main__":
    main()
