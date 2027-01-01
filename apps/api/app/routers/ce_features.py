from __future__ import annotations

import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud import ce_features as crud
from app.crud.locks import lock_record
from app.db import get_db
from app.integrations.argocd.parser import parse_sync_event
from app.integrations.generic_incident.parser import parse_generic_incident
from app.integrations.github.parser import check_codeowners_approval, parse_pr_event
from app.integrations.pagerduty.parser import parse_incident_webhook
from app.integrations.terraform.parser import parse_plan, redact_plan
from app.models.decision_record import DecisionRecord
from app.schemas.learning_note import LearningNoteCreate
from app.security.auth import READ, WRITE, require, webhook

router = APIRouter(prefix="/api/v1")


github = webhook("github_webhook_secret", "x-hub-signature-256", "sha256=", "github")
pagerduty = webhook("pagerduty_webhook_secret", "x-pagerduty-signature", "v1=", "pagerduty")
ingest = require("ingest", "admin")


@router.post(
    "/ingest/github/pr",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(github)],
)
async def ingest_github_pr(
    payload: dict[str, Any],
    response: Response,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    parsed = parse_pr_event(payload)
    if not isinstance(payload.get("pull_request"), dict):
        # ping, push and other events sent to the same URL
        response.status_code = status.HTTP_200_OK
        return {"ignored": "not a pull_request event"}
    number = parsed["pr_number"]
    if number is not None and not (isinstance(number, int) and 0 <= number < 2**31):
        raise HTTPException(status_code=422, detail="pull_request.number is not valid")
    record, created = await crud.upsert_from_github_pr(
        db, parsed, payload, _codeowners_evidence(payload)
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return crud.serialize_record(record)


@router.post(
    "/decision-records/{record_id}/terraform-plan",
    dependencies=[Depends(require(*WRITE, "ingest"))],
)
async def ingest_terraform_plan(
    record_id: uuid.UUID,
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    if not await lock_record(db, record_id):
        raise HTTPException(status_code=404, detail="Decision record not found")
    # An empty or unrelated body must not wipe the recorded resources.
    if "format_version" not in payload and "resource_changes" not in payload:
        raise HTTPException(status_code=422, detail="Not a `terraform show -json` plan")
    updated = await crud.add_changed_resources(
        db, record_id, parse_plan(payload), redact_plan(payload)
    )
    return crud.serialize_record(updated)


@router.post(
    "/decision-records/{record_id}/learning-notes",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(require(*WRITE))],
)
async def add_learning_note(
    record_id: uuid.UUID,
    data: LearningNoteCreate,
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    await lock_record(db, record_id)
    record = await crud.get_record_detail(db, record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Decision record not found")
    updated = await crud.add_learning_note(db, record, data.note, data.author)
    return crud.serialize_record(updated)


@router.post(
    "/ingest/argocd",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(ingest)],
)
async def ingest_argocd(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    event = parse_sync_event(payload)
    record = await _record_for_event(db, payload.get("decision_record_id"), event.get("revision"))
    if record is None:
        raise HTTPException(status_code=404, detail="Decision record not found")
    updated = await crud.add_deployment_event(db, record.id, event)
    return crud.serialize_record(updated)


@router.post(
    "/ingest/pagerduty",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(pagerduty)],
)
async def ingest_pagerduty(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    correlations = []
    for incident in parse_incident_webhook(payload):
        correlations.extend(await crud.correlate_incident(db, incident))
    return {
        "correlated_count": len(correlations),
        "correlations": [crud.serialize_incident(item) for item in correlations],
    }


@router.post(
    "/ingest/incidents/generic",
    status_code=status.HTTP_201_CREATED,
    dependencies=[Depends(ingest)],
)
async def ingest_generic_incident(
    payload: dict[str, Any],
    db: AsyncSession = Depends(get_db),
) -> dict[str, Any]:
    correlations = await crud.correlate_incident(db, parse_generic_incident(payload))
    return {
        "correlated_count": len(correlations),
        "correlations": [crud.serialize_incident(item) for item in correlations],
    }


@router.get("/dashboard", dependencies=[Depends(require(*READ))])
async def dashboard(db: AsyncSession = Depends(get_db)) -> dict[str, int]:
    return await crud.dashboard_summary(db)


@router.get("/resources/timeline", dependencies=[Depends(require(*READ))])
async def resource_timeline(
    limit: int = Query(500, ge=1, le=1000),
    offset: int = Query(0, ge=0),
    db: AsyncSession = Depends(get_db),
) -> list[dict[str, Any]]:
    return await crud.changed_resource_timeline(db, limit, offset)


async def _record_for_event(
    db: AsyncSession,
    record_id: str | None,
    revision: str | None,
) -> DecisionRecord | None:
    if record_id:
        try:
            parsed_id = uuid.UUID(str(record_id))
        except ValueError:
            return None
        return await crud.get_record_detail(db, parsed_id)
    if revision:
        # Several records can share a commit. The newest one is the change being deployed.
        record = await db.scalar(
            select(DecisionRecord)
            .where(DecisionRecord.commit_sha == str(revision))
            .order_by(DecisionRecord.created_at.desc())
            .limit(1)
        )
        if record:
            return await crud.get_record_detail(db, record.id)
    return None


def _codeowners_evidence(payload: dict[str, Any]) -> dict[str, Any] | None:
    pr = payload.get("pull_request") or {}
    codeowners_text = payload.get("codeowners") or payload.get("codeowners_text")
    if not codeowners_text:
        return None
    # In GitHub's own payload pull_request.changed_files is a count, not a list.
    files = next(
        (f for f in (pr.get("changed_files"), payload.get("changed_files")) if isinstance(f, list)),
        [],
    )
    return check_codeowners_approval(
        changed_files=files,
        codeowners_text=str(codeowners_text),
        reviews=payload.get("reviews") or [],
    )
