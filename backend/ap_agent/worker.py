"""Background worker: `python -m ap_agent.worker`.

Why a PostgreSQL-backed worker instead of Celery/RQ (same decision as Project 1's ADR): tasks are inserted in the same
transaction as the business change that needs them (outbox semantics: no lost or phantom jobs), claimed with
`FOR UPDATE SKIP LOCKED` under a lease (a crashed worker's task is reclaimed when its lease expires), retried with
bounded exponential backoff, and parked as `dead` after max attempts. Redis is not needed for correctness.

The worker principal can advance workflow steps but holds no approval permission and never decides approvals.
"""

from __future__ import annotations

import asyncio
import logging
import os
import signal
import socket
import uuid
from datetime import UTC, datetime, timedelta

from integration_core import TenantContext, tenant_scope
from integration_core.observability import configure_json_logging
from integration_core.errors import IntegrationError
from sqlalchemy import select

from .config import get_settings
from .db import system_session, tenant_session
from .errors import DomainError
from .models import Invoice, Organization, Task, WorkflowInstance
from .services import approvals, intake, payments, processing, queue, workflow

log = logging.getLogger("ap_agent.worker")
WORKER_ID = f"worker-{socket.gethostname()}-{os.getpid()}"


async def handle(task: Task) -> None:
    org_id = task.org_id
    p = task.payload or {}
    ctx = TenantContext(tenant_id=str(org_id), actor_id=WORKER_ID, actor_type="worker",
                        correlation_id=task.correlation_id or uuid.uuid4().hex)
    with tenant_scope(ctx):
        if task.kind == "process_invoice":
            await processing.run(org_id, uuid.UUID(p["invoice_id"]))
        elif task.kind == "prepare_payment":
            async with tenant_session(org_id) as s:
                inv = (await s.execute(select(Invoice).where(Invoice.id == uuid.UUID(p["invoice_id"]))
                                       .with_for_update(key_share=True))).scalar_one()
                if inv.state == "approved":
                    await payments.prepare_instruction(s, inv, actor_id=WORKER_ID, actor_type="worker")
        elif task.kind == "submit_payment":
            async with tenant_session(org_id) as s:
                org = await s.get(Organization, org_id)
                await payments.submit_instruction(s, uuid.UUID(p["instruction_id"]), org.settings, actor_id=WORKER_ID)
        elif task.kind == "poll_mailbox":
            async with tenant_session(org_id) as s:
                org = await s.get(Organization, org_id)
                stats = await intake.poll_mailbox(s, org)
                if stats["messages"]:
                    log.info("mailbox polled", extra={"org": str(org_id), **stats})
        else:
            raise DomainError(f"unknown task kind {task.kind}")


async def run_one() -> bool:
    s = get_settings()
    async with system_session() as session:
        task = await queue.claim(session, WORKER_ID, s.worker_lease_seconds)
        if not task:
            return False
        tid, kind = task.id, task.kind
    try:
        await handle(task)
    except (DomainError, IntegrationError, Exception) as e:  # noqa: BLE001 - every failure is recorded on the task
        retryable = not isinstance(e, DomainError)
        async with system_session() as session:
            status = await queue.fail(session, tid, f"{type(e).__name__}: {e}", retryable=retryable)
        log.warning("task failed", extra={"task": str(tid), "kind": kind, "status": status, "error": str(e)[:300]})
        return True
    async with system_session() as session:
        await queue.finish(session, tid)
    return True


async def sweep() -> None:
    """Periodic duties per tenant: approval expiry, workflow timeouts, mailbox polling."""
    async with system_session() as s:
        orgs = [o.id for o in (await s.execute(select(Organization))).scalars()]
    now = datetime.now(UTC)
    for org_id in orgs:
        with tenant_scope(TenantContext(tenant_id=str(org_id), actor_id="sweeper", actor_type="worker")):
            async with tenant_session(org_id) as s:
                n = await approvals.expire_due(s)
                if n:
                    log.info("approvals expired", extra={"org": str(org_id), "count": n})
                stuck = (await s.execute(select(WorkflowInstance).where(
                    WorkflowInstance.deadline_at < now, WorkflowInstance.state.in_(list(processing.STEP_STATES)),
                    WorkflowInstance.waiting_on == "worker").limit(50))).scalars().all()
                for wf in stuck:
                    # re-drive a step whose worker crashed or timed out (idempotent per state)
                    wf.deadline_at = now + timedelta(minutes=10)
                    await queue.enqueue(s, org_id, "process_invoice", {"invoice_id": str(wf.invoice_id)},
                                        dedupe_key=f"process:{wf.invoice_id}")
                await queue.enqueue(s, org_id, "poll_mailbox", {}, dedupe_key=f"mailbox:{org_id}")


_wake: asyncio.Event | None = None
_hot_until = 0.0
HOT_WINDOW_SECONDS = 60.0


def wake() -> None:
    """Called by the API after a write request: poll at full speed for a while (work was probably just queued).
    A no-op when no worker runs in this process."""
    global _hot_until
    if _wake is not None:
        _hot_until = asyncio.get_running_loop().time() + HOT_WINDOW_SECONDS
        _wake.set()


async def run_loop(stop: asyncio.Event) -> None:
    """The worker loop. Busy: back-to-back. Recently woken: every worker_poll_seconds. Idle: doubling back-off up to
    worker_idle_poll_seconds, so a serverless database is not kept awake by polling."""
    global _wake
    s = get_settings()
    loop = asyncio.get_running_loop()
    _wake = asyncio.Event()
    log.info("worker started", extra={"worker": WORKER_ID})
    last_sweep = -1e9
    delay = s.worker_poll_seconds
    try:
        while not stop.is_set():
            if loop.time() - last_sweep > s.worker_sweep_seconds:
                try:
                    await sweep()
                except Exception:  # noqa: BLE001
                    log.exception("sweep failed")
                last_sweep = loop.time()
            try:
                did = await run_one()
            except Exception:  # noqa: BLE001
                log.exception("worker loop error")
                did = False
            if did:
                delay = s.worker_poll_seconds
                continue
            if loop.time() < _hot_until:
                delay = s.worker_poll_seconds
            else:
                delay = min(max(delay * 2, s.worker_poll_seconds), max(s.worker_idle_poll_seconds, s.worker_poll_seconds))
            _wake.clear()
            stop_task = asyncio.ensure_future(stop.wait())
            wake_task = asyncio.ensure_future(_wake.wait())
            try:
                await asyncio.wait({stop_task, wake_task}, timeout=delay, return_when=asyncio.FIRST_COMPLETED)
            finally:
                stop_task.cancel()
                wake_task.cancel()
    finally:
        _wake = None
        log.info("worker stopped")


async def main() -> None:
    configure_json_logging(level=os.environ.get("AP_LOG_LEVEL", "INFO"))
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except NotImplementedError:  # Windows event loops: Ctrl+C raises KeyboardInterrupt instead
            pass
    await run_loop(stop)


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:  # Windows: no signal handler, Ctrl+C lands here
        pass
