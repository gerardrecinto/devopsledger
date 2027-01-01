import json
import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import inspect, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.crud.locks import lock_record
from app.db import get_db
from app.models.approval_evidence import ApprovalEvidence
from app.models.audit_event import AuditEvent
from app.models.decision_record import DecisionRecord
from app.security.audit import verify
from app.security.auth import Principal, require

router = APIRouter(prefix="/api/v1")


class ApprovalCreate(BaseModel):
    approved: bool = True
    reason: str | None = Field(default=None, max_length=2000)


@router.post("/decision-records/{record_id}/approvals", status_code=status.HTTP_201_CREATED)
async def approve_change(
    record_id: uuid.UUID,
    data: ApprovalCreate,
    principal: Principal = Depends(require("approver")),
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    """Separation of duties: whoever wrote or changed a record cannot approve it."""
    if settings.auth_mode == "disabled":
        raise HTTPException(409, "Approvals need AUTH_MODE=oidc, so the approver is known")
    await lock_record(db, record_id)
    record = await db.get(DecisionRecord, record_id)
    if record is None:
        raise HTTPException(404, "Decision record not found")
    touched = await db.scalar(
        select(AuditEvent.seq)
        .where(
            AuditEvent.record_id == record_id,
            AuditEvent.actor == principal.subject,
            AuditEvent.entity != ApprovalEvidence.__tablename__,
        )
        .limit(1)
    )
    if touched is not None or (record.author or "").lower() in principal.names:
        raise HTTPException(403, "You wrote or changed this record, so someone else must approve")
    approval = ApprovalEvidence(
        decision_record_id=record_id,
        source="devopsledger",
        approver=principal.subject,
        required=True,
        approved=data.approved,
        reason=data.reason,
    )
    db.add(approval)
    await db.commit()
    return {
        "id": str(approval.id),
        "decision_record_id": str(record_id),
        "approver": approval.approver,
        "approved": approval.approved,
        "reason": approval.reason,
    }


@router.get("/audit/verify", dependencies=[Depends(require("auditor", "admin"))])
async def verify_audit_log(
    expected_head: str | None = None, db: AsyncSession = Depends(get_db)
) -> dict[str, Any]:
    return await db.run_sync(verify, expected_head)


@router.get("/audit/export", dependencies=[Depends(require("auditor", "admin"))])
async def export_audit_log(db: AsyncSession = Depends(get_db)) -> Response:
    """One JSON object per line, with everything needed to recompute the chain offline."""
    columns = [c.key for c in inspect(AuditEvent).column_attrs]
    rows = await db.scalars(select(AuditEvent).order_by(AuditEvent.seq))
    lines = [json.dumps({c: getattr(row, c) for c in columns}, default=str) for row in rows]
    return Response("".join(line + "\n" for line in lines), media_type="application/x-ndjson")
