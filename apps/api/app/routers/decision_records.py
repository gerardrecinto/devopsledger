import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import decision_record as crud
from app.crud.approvals import supersede_approvals
from app.crud.ce_features import get_record_detail, serialize_record
from app.crud.locks import lock_record
from app.db import get_db
from app.schemas.decision_record import (
    DecisionRecordCreate,
    DecisionRecordDetail,
    DecisionRecordSummary,
    DecisionRecordUpdate,
)
from app.security.auth import READ, WRITE, require

router = APIRouter(prefix="/api/v1/decision-records")


@router.get("", response_model=list[DecisionRecordSummary], dependencies=[Depends(require(*READ))])
async def list_records(
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list:
    """Newest first. Page with limit and offset."""
    return await crud.list_decision_records(db, limit, offset)


@router.post(
    "", response_model=DecisionRecordDetail, status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(*WRITE))],
)
async def create_record(
    data: DecisionRecordCreate, db: AsyncSession = Depends(get_db)
) -> object:
    return await crud.create_decision_record(db, data)


@router.get("/{record_id}", dependencies=[Depends(require(*READ))])
async def get_record(record_id: uuid.UUID, db: AsyncSession = Depends(get_db)) -> dict[str, Any]:
    """The whole record: resources, risk, approvals, deployments, incidents and notes."""
    record = await get_record_detail(db, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Decision record not found")
    return serialize_record(record)


@router.patch(
    "/{record_id}", response_model=DecisionRecordDetail,
    dependencies=[Depends(require(*WRITE))],
)
async def update_record(
    record_id: uuid.UUID,
    data: DecisionRecordUpdate,
    db: AsyncSession = Depends(get_db),
) -> object:
    await lock_record(db, record_id)
    record = await crud.get_decision_record(db, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Decision record not found")
    await supersede_approvals(db, record_id)
    return await crud.update_decision_record(db, record, data)


@router.delete(
    "/{record_id}", status_code=status.HTTP_204_NO_CONTENT,
    dependencies=[Depends(require("admin"))],
)
async def delete_record(
    record_id: uuid.UUID, db: AsyncSession = Depends(get_db)
) -> None:
    await lock_record(db, record_id)
    record = await crud.get_decision_record(db, record_id)
    if not record:
        raise HTTPException(status_code=404, detail="Decision record not found")
    await crud.delete_decision_record(db, record)
