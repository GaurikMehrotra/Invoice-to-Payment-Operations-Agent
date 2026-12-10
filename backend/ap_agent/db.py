"""Async SQLAlchemy engine and tenant-bound sessions.

Every tenant-scoped session sets `app.current_org` (and `app.current_user`) with SET LOCAL, so PostgreSQL row-level
security restricts rows even if an application-level filter were missed. Application filters stay the primary control.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from .config import get_settings

_settings = get_settings()
engine = create_async_engine(_settings.database_url, pool_pre_ping=True, pool_size=10, max_overflow=10)
SessionFactory = async_sessionmaker(engine, expire_on_commit=False)


async def bind_tenant(session: AsyncSession, org_id: uuid.UUID | str | None, user_id: uuid.UUID | str | None = None) -> None:
    await session.execute(text("SELECT set_config('app.current_org', :o, true)"), {"o": str(org_id or "")})
    await session.execute(text("SELECT set_config('app.current_user', :u, true)"), {"u": str(user_id or "")})


@asynccontextmanager
async def tenant_session(org_id: uuid.UUID | str, user_id: uuid.UUID | str | None = None) -> AsyncIterator[AsyncSession]:
    """One transaction bound to one tenant. Commits on success, rolls back on error."""
    async with SessionFactory() as session:
        async with session.begin():
            await bind_tenant(session, org_id, user_id)
            yield session


@asynccontextmanager
async def system_session() -> AsyncIterator[AsyncSession]:
    """Transaction without tenant binding: only non-tenant tables (users, sessions, task queue, tokens) are visible."""
    async with SessionFactory() as session:
        async with session.begin():
            await bind_tenant(session, None, None)
            yield session
