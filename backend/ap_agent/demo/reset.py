"""DEVELOPMENT ONLY: wipe all application data from the local database (keeps the schema).

    python -m ap_agent.demo.reset --yes

Refuses to run unless AP_ENVIRONMENT is development and the migration (owner) URL is used, because append-only audit
tables can only be truncated by the schema owner.
"""

from __future__ import annotations

import asyncio
import shutil
import sys

from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from ..config import get_settings


async def main() -> None:
    s = get_settings()
    if not s.is_dev or "--yes" not in sys.argv:
        raise SystemExit("refusing: development environment and --yes are required")
    eng = create_async_engine(s.migration_database_url)
    async with eng.begin() as c:
        tables = (await c.execute(text("SELECT string_agg(quote_ident(tablename), ', ') FROM pg_tables "
                                       "WHERE schemaname='public' AND tablename <> 'alembic_version'"))).scalar_one()
        await c.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
    await eng.dispose()
    for d in (s.storage_root, s.mailbox_root):
        shutil.rmtree(d, ignore_errors=True)
    print("development database and local object store cleared")


if __name__ == "__main__":
    asyncio.run(main())
