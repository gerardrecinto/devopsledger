"""python -m app.security.verify [expected_head]. Exits 1 on any problem, for cron or CI."""
import asyncio
import json
import sys

from app.db import engine, session_factory
from app.security.audit import verify


async def main() -> int:
    head = sys.argv[1] if len(sys.argv) > 1 else None
    async with session_factory() as db:
        result = await db.run_sync(verify, head)
    await engine.dispose()
    print(json.dumps(result, indent=2))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
