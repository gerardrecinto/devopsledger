"""Serialize writers. Webhooks are redelivered and CI jobs retry, often at the same moment."""
import uuid

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.decision_record import DecisionRecord


async def lock_key(db: AsyncSession, key: str) -> None:
    """Held until commit. SQLite already allows only one writer."""
    if db.get_bind().dialect.name == "postgresql":
        # The two-argument form cannot collide with the audit log's lock.
        await db.execute(text("SELECT pg_advisory_xact_lock(1, hashtext(:k))"), {"k": key})


async def lock_record(db: AsyncSession, record_id: uuid.UUID) -> bool:
    """FOR NO KEY UPDATE, so inserts that only reference the record do not deadlock with us.

    False means the record is gone, possibly deleted while we waited.
    """
    found = await db.scalar(
        select(DecisionRecord.id)
        .where(DecisionRecord.id == record_id)
        .with_for_update(key_share=True)
    )
    return found is not None
