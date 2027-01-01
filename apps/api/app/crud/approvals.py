import uuid

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.approval_evidence import ApprovalEvidence


async def supersede_approvals(
    db: AsyncSession, record_id: uuid.UUID, sources: tuple[str, ...] = ("devopsledger",)
) -> None:
    """An approval covers what the approver saw. A later change voids it."""
    approvals = await db.scalars(
        select(ApprovalEvidence).where(
            ApprovalEvidence.decision_record_id == record_id,
            ApprovalEvidence.source.in_(sources),
            ApprovalEvidence.approved.is_(True),
        )
    )
    for approval in approvals:
        approval.approved = False
        approval.reason = "superseded by a later change"
