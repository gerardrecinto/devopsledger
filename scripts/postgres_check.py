"""CI: against real PostgreSQL, the log accepts concurrent writes and refuses changes.

Run from apps/api after `alembic upgrade head`.
"""
import asyncio
import uuid

from sqlalchemy import text

from app.crud import ce_features as crud
from app.crud.decision_record import delete_decision_record as crud_delete
from app.crud.decision_record import get_decision_record
from app.crud.locks import lock_record
from app.db import engine, session_factory
from app.integrations.generic_incident.parser import parse_generic_incident
from app.integrations.github.parser import parse_pr_event
from app.models.decision_record import DecisionRecord
from app.security.audit import verify


async def write(i: int) -> None:
    async with session_factory() as db:
        db.add(DecisionRecord(title=f"concurrent {i}"))
        await db.commit()


async def redelivered() -> None:
    """The same webhook and the same plan, many at once, must be stored once."""
    payload = {"repository": {"full_name": "ci/race"}, "pull_request": {"title": "t", "number": 7}}
    service = {"title": "down", "url": "https://ci/i/1", "service": "race"}
    plan = [{"address": "null_resource.a", "resource_type": "null_resource", "actions": ["create"]}]

    async def pull_request() -> uuid.UUID:
        async with session_factory() as db:
            record, _ = await crud.upsert_from_github_pr(db, parse_pr_event(payload), payload)
            return record.id

    ids = set(await asyncio.gather(*(pull_request() for _ in range(8))))
    assert len(ids) == 1, ids
    record_id = ids.pop()

    async def terraform(i: int) -> None:
        async with session_factory() as db:
            await crud.add_changed_resources(db, record_id, plan, {"plan": i % 2})

    await asyncio.gather(*(terraform(i) for i in range(8)))
    async with session_factory() as db:
        record = await crud.get_record_detail(db, record_id)
        assert len(record.changed_resources) == 1, record.changed_resources
        record.service_name = "race"
        await db.commit()

    async def incident() -> None:
        async with session_factory() as db:
            await crud.correlate_incident(db, parse_generic_incident(service))

    await asyncio.gather(*(incident() for _ in range(8)))
    async with session_factory() as db:
        record = await crud.get_record_detail(db, record_id)
        assert len(record.incident_correlations) == 1, record.incident_correlations

    # A delete racing writers must end in "not found", never a server error.
    async def late(i: int) -> None:
        async with session_factory() as db:
            if i == 3:
                await lock_record(db, record_id)
                await crud_delete(db, await get_decision_record(db, record_id))
                return
            try:
                await crud.add_changed_resources(db, record_id, plan, {"plan": i})
            except LookupError:
                pass

    await asyncio.gather(*(late(i) for i in range(8)))


async def main() -> None:
    await asyncio.gather(*(write(i) for i in range(20)))
    await redelivered()
    async with session_factory() as db:
        result = await db.run_sync(verify)
    assert result["ok"] and result["events"] >= 20, result
    for statement in (
        "UPDATE audit_events SET actor = 'x'",
        "DELETE FROM audit_events",
        "TRUNCATE audit_events",
    ):
        try:
            async with engine.begin() as connection:
                await connection.execute(text(statement))
        except Exception as err:
            assert "append-only" in str(err), err
        else:
            raise AssertionError(f"allowed: {statement}")
    await engine.dispose()
    print(f"ok: {result['events']} events, head {result['head']}")


asyncio.run(main())
