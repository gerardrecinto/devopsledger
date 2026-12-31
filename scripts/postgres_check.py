"""CI: against real PostgreSQL, the log accepts concurrent writes and refuses changes.

Run from apps/api after `alembic upgrade head`.
"""
import asyncio

from sqlalchemy import text

from app.db import engine, session_factory
from app.models.decision_record import DecisionRecord
from app.security.audit import verify


async def write(i: int) -> None:
    async with session_factory() as db:
        db.add(DecisionRecord(title=f"concurrent {i}"))
        await db.commit()


async def main() -> None:
    await asyncio.gather(*(write(i) for i in range(20)))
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
