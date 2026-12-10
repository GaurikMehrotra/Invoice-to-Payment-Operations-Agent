"""PostgreSQL implementations of integration_core store protocols:
IdempotencyStore, RecordStateStore, CursorStore, DeadLetterSink and webhook ReplayGuard."""

from __future__ import annotations

import uuid
from typing import Any

from integration_core import Cursor, RecordState
from integration_core.sync import DeadLetter
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from ..models import DeadLetterRow, IdempotencyRecord, RecordStateRow, SyncCursor, WebhookDelivery


class DbIdempotencyStore:
    """claim() is atomic: INSERT ... ON CONFLICT DO NOTHING on a primary key."""

    def __init__(self, session: AsyncSession, org_id: uuid.UUID | None):
        self.session, self.org_id = session, org_id

    async def claim(self, key: str) -> bool:
        res = await self.session.execute(insert(IdempotencyRecord).values(key=key, org_id=self.org_id, status="claimed")
                                         .on_conflict_do_nothing(index_elements=["key"]).returning(IdempotencyRecord.key))
        return res.scalar_one_or_none() is not None

    async def complete(self, key: str, result: dict) -> None:
        await self.session.execute(update(IdempotencyRecord).where(IdempotencyRecord.key == key)
                                   .values(status="completed", result=result))

    async def release(self, key: str) -> None:
        await self.session.execute(delete(IdempotencyRecord).where(IdempotencyRecord.key == key,
                                                                    IdempotencyRecord.status == "claimed"))

    async def get(self, key: str) -> IdempotencyRecord | None:
        return await self.session.get(IdempotencyRecord, key)


class DbRecordStateStore:
    def __init__(self, session: AsyncSession, org_id: uuid.UUID, connection_id: uuid.UUID, entity: str):
        self.session, self.org_id, self.connection_id, self.entity = session, org_id, connection_id, entity

    async def get(self, external_id: str) -> RecordState | None:
        row = (await self.session.execute(select(RecordStateRow).where(
            RecordStateRow.connection_id == self.connection_id, RecordStateRow.entity == self.entity,
            RecordStateRow.external_id == external_id))).scalar_one_or_none()
        if not row:
            return None
        return RecordState(target_key=row.target_key, content_hash=row.content_hash, baseline=row.baseline,
                           source_updated_at=row.source_updated_at)

    async def put(self, external_id: str, state: RecordState) -> None:
        stmt = insert(RecordStateRow).values(org_id=self.org_id, connection_id=self.connection_id, entity=self.entity,
                                             external_id=external_id, target_key=state.target_key,
                                             content_hash=state.content_hash, baseline=state.baseline,
                                             source_updated_at=state.source_updated_at)
        stmt = stmt.on_conflict_do_update(
            index_elements=["connection_id", "entity", "external_id"],
            set_={"target_key": stmt.excluded.target_key, "content_hash": stmt.excluded.content_hash,
                  "baseline": stmt.excluded.baseline, "source_updated_at": stmt.excluded.source_updated_at})
        await self.session.execute(stmt)


class DbCursorStore:
    """Cursor persisted in the same transaction as the batch results it covers."""

    def __init__(self, session: AsyncSession, org_id: uuid.UUID):
        self.session, self.org_id = session, org_id

    async def load(self, scope: str) -> Cursor | None:
        row = (await self.session.execute(select(SyncCursor).where(SyncCursor.org_id == self.org_id,
                                                                   SyncCursor.scope == scope))).scalar_one_or_none()
        return Cursor.model_validate(row.cursor) if row else None

    async def save(self, scope: str, cursor: Cursor) -> None:
        stmt = insert(SyncCursor).values(org_id=self.org_id, scope=scope, cursor=cursor.model_dump(mode="json"))
        await self.session.execute(stmt.on_conflict_do_update(index_elements=["org_id", "scope"],
                                                              set_={"cursor": stmt.excluded.cursor}))


class DbDeadLetterSink:
    def __init__(self, session: AsyncSession, payload: dict[str, Any] | None = None):
        self.session, self.payload = session, payload

    async def put(self, letter: DeadLetter) -> None:
        self.session.add(DeadLetterRow(org_id=uuid.UUID(letter.tenant_id), job_ref=letter.job_id,
                                       record_ref=letter.record_ref, external_id=letter.external_id,
                                       error=letter.error.model_dump(mode="json"), attempts=letter.attempts,
                                       replay_eligible=letter.replay_eligible, payload=self.payload))
        await self.session.flush()


class DbReplayGuard:
    """integration_core.webhooks.ReplayGuard backed by the unique (endpoint_id, event_id) constraint."""

    def __init__(self, session: AsyncSession, org_id: uuid.UUID, event_type: str = "invoice.received"):
        self.session, self.org_id, self.event_type = session, org_id, event_type
        self.last_id: uuid.UUID | None = None

    async def remember(self, scope: str, event_id: str) -> bool:
        res = await self.session.execute(insert(WebhookDelivery).values(
            org_id=self.org_id, endpoint_id=uuid.UUID(scope), event_id=event_id, event_type=self.event_type,
            status="accepted").on_conflict_do_nothing(index_elements=["endpoint_id", "event_id"])
            .returning(WebhookDelivery.id))
        self.last_id = res.scalar_one_or_none()
        return self.last_id is not None
