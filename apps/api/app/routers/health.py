import asyncio
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.db import get_db

router = APIRouter()


@router.get("/health")
def health_check() -> dict:
    return {
        "status": "ok",
        "timestamp": datetime.now(UTC).isoformat(),
        "service": "devopsledger-api",
    }


@router.get("/ready")
async def readiness(db: AsyncSession = Depends(get_db)) -> dict:
    """/health says the process is up. This says it can serve, which needs the database."""
    try:
        await asyncio.wait_for(db.execute(text("SELECT 1")), timeout=3)
    except Exception as err:
        raise HTTPException(503, "Database unavailable") from err
    return {"status": "ready"}
