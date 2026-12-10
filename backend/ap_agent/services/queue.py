"""Transactional PostgreSQL task queue (outbox semantics, SKIP LOCKED, leases, bounded retries).

Rationale (same ADR as Project 1): tasks are enqueued in the same transaction as the business change that requires
them, so there are no lost or phantom jobs and no broker dependency. Redis is used only for rate limiting.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from integration_core import get_correlation_id
from sqlalchemy import or_, select, text, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import Task


async def enqueue(session: AsyncSession, org_id: uuid.UUID, kind: str, payload: dict, *, dedupe_key: str | None = None,
                  delay_seconds: float = 0, max_attempts: int = 3) -> None:
    stmt = insert(Task).values(id=uuid.uuid4(), org_id=org_id, kind=kind, payload=payload, dedupe_key=dedupe_key,
                               max_attempts=max_attempts, correlation_id=get_correlation_id(),
                               run_at=datetime.now(UTC) + timedelta(seconds=delay_seconds))
    if dedupe_key:
        stmt = stmt.on_conflict_do_nothing(index_elements=["dedupe_key"],
                                           index_where=text("status IN ('queued','running') AND dedupe_key IS NOT NULL"))
    await session.execute(stmt)


async def claim(session: AsyncSession, worker_id: str, lease_seconds: int) -> Task | None:
    now = datetime.now(UTC)
    task = (await session.execute(
        select(Task).where(or_(Task.status == "queued",
                               (Task.status == "running") & (Task.lease_until < now)),  # recover crashed workers
                           Task.run_at <= now)
        .order_by(Task.run_at).limit(1).with_for_update(skip_locked=True))).scalar_one_or_none()
    if not task:
        return None
    task.status, task.locked_by = "running", worker_id
    task.lease_until = now + timedelta(seconds=lease_seconds)
    task.attempts += 1
    await session.flush()
    return task


async def finish(session: AsyncSession, task_id: uuid.UUID) -> None:
    await session.execute(update(Task).where(Task.id == task_id).values(status="done", lease_until=None))


async def fail(session: AsyncSession, task_id: uuid.UUID, error: str, *, retryable: bool) -> str:
    task = await session.get(Task, task_id)
    if retryable and task.attempts < task.max_attempts:
        backoff = min(300, 5 * 2 ** (task.attempts - 1))
        task.status, task.run_at, task.lease_until = "queued", datetime.now(UTC) + timedelta(seconds=backoff), None
    else:
        task.status = "dead"
    task.last_error = error[:2000]
    return task.status
