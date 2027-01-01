from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import String, Text, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.config import settings
from app.crud.approvals import supersede_approvals
from app.crud.locks import lock_key, lock_record
from app.integrations.github.parser import parse_pr_event
from app.integrations.terraform.parser import HIDDEN
from app.models.approval_evidence import ApprovalEvidence
from app.models.change_source import ChangeSource
from app.models.changed_resource import ChangedResource
from app.models.decision_record import DecisionRecord
from app.models.deployment_event import DeploymentEvent
from app.models.incident_correlation import IncidentCorrelation
from app.models.learning_note import LearningNote
from app.models.risk_assessment import RiskAssessment
from app.models.rollback_assessment import RollbackAssessment
from app.scoring import score_risk, score_rollback_readiness


async def get_record_detail(db: AsyncSession, record_id: uuid.UUID) -> DecisionRecord | None:
    result = await db.execute(
        select(DecisionRecord)
        .options(
            selectinload(DecisionRecord.changed_resources),
            selectinload(DecisionRecord.change_sources),
            selectinload(DecisionRecord.risk_assessment),
            selectinload(DecisionRecord.rollback_assessment),
            selectinload(DecisionRecord.deployment_events),
            selectinload(DecisionRecord.incident_correlations),
            selectinload(DecisionRecord.learning_notes),
            selectinload(DecisionRecord.approval_evidence),
        )
        .where(DecisionRecord.id == record_id)
        .execution_options(populate_existing=True)
    )
    return result.scalar_one_or_none()


# Taken from GitHub. environment, service_name and status belong to the people using the ledger.
_PR_FIELDS = ("title", "description", "author", "commit_sha", "pr_url", "jira_issues")


async def upsert_from_github_pr(
    db: AsyncSession,
    parsed: dict[str, Any],
    raw_payload: dict[str, Any],
    codeowners: dict[str, Any] | None = None,
) -> tuple[DecisionRecord, bool]:
    """One record per repository and PR number. Returns the record and whether it is new."""
    parsed = _fit(DecisionRecord, parsed)
    repository, number = parsed.get("repository"), parsed.get("pr_number")
    record = None
    if repository and number is not None:
        await lock_key(db, f"pr:{repository}#{number}")
        record = await db.scalar(
            select(DecisionRecord)
            .where(DecisionRecord.repository == repository, DecisionRecord.pr_number == number)
            .order_by(DecisionRecord.created_at.desc())
            .limit(1)
        )
    if record is not None:
        if await lock_record(db, record.id):
            await db.refresh(record)
        else:
            record = None  # deleted while we waited
    created = record is None
    changed = store = True
    if record is None:
        record = DecisionRecord(**parsed)
        db.add(record)
        await db.flush()
    else:
        previous = await db.scalar(
            select(ChangeSource.raw_payload)
            .where(
                ChangeSource.decision_record_id == record.id,
                ChangeSource.source_type == "github_pr",
            )
            .order_by(ChangeSource.created_at.desc())
            .limit(1)
        )
        if _older(raw_payload, previous):
            return await _detail(db, record.id), False
        # Apply only what changed on GitHub, so a redelivery keeps edits made in the ledger.
        if previous:
            before = _fit(DecisionRecord, parse_pr_event(previous))
            updates = {k: parsed[k] for k in _PR_FIELDS if parsed.get(k) != before.get(k)}
        else:
            # First delivery for a record made by hand: fill the gaps, overwrite nothing.
            updates = {
                k: parsed[k] for k in _PR_FIELDS if parsed.get(k) and not getattr(record, k)
            }
        changed = bool(updates)
        # Remember the newest delivery too, so an older one cannot undo what it said.
        store = changed or not previous or _older(previous, raw_payload)
        if changed:
            await supersede_approvals(db, record.id, ("devopsledger", "github_codeowners"))
            for field, value in updates.items():
                setattr(record, field, value)
    if store:
        db.add(
            ChangeSource(
                decision_record_id=record.id,
                source_type="github_pr",
                external_id=str(number) if number is not None else None,
                url=parsed.get("pr_url"),
                raw_payload=raw_payload,
            )
        )
    if changed:
        await _upsert_rollback(db, record.id, score_rollback_readiness(record.description))
        await reassess(db, record)
    if codeowners:
        await _upsert_codeowners(db, record.id, _fit(ApprovalEvidence, codeowners))
    await db.commit()
    return await _detail(db, record.id), created


async def add_changed_resources(
    db: AsyncSession,
    record_id: uuid.UUID,
    changed_resources: list[dict[str, Any]],
    raw_payload: dict[str, Any],
) -> DecisionRecord:
    """The latest plan replaces the previous one. Sending the same plan again does nothing."""
    if not await lock_record(db, record_id):
        raise LookupError(record_id)
    previous = await db.scalar(
        select(ChangeSource.raw_payload)
        .where(
            ChangeSource.decision_record_id == record_id,
            ChangeSource.source_type == "terraform_plan",
        )
        .order_by(ChangeSource.created_at.desc())
        .limit(1)
    )
    # Two plans that differ only in a hidden value look alike, so those always count as new.
    if previous == raw_payload and HIDDEN not in json.dumps(raw_payload):
        return await _detail(db, record_id)
    await supersede_approvals(db, record_id)
    old = await db.scalars(
        select(ChangedResource).where(ChangedResource.decision_record_id == record_id)
    )
    for resource in old:
        await db.delete(resource)
    db.add(
        ChangeSource(
            decision_record_id=record_id,
            source_type="terraform_plan",
            raw_payload=raw_payload,
        )
    )
    for resource in changed_resources:
        db.add(ChangedResource(decision_record_id=record_id, **_fit(ChangedResource, resource)))

    record = await db.get(DecisionRecord, record_id)
    risk = score_risk(
        environment=record.environment,
        changed_resources=changed_resources,
        config_path=settings.risk_rules_path,
    )
    await _upsert_risk(db, record_id, risk)
    await _upsert_rollback(db, record_id, score_rollback_readiness(record.description))
    await db.commit()
    return await _detail(db, record_id)


async def reassess(db: AsyncSession, record: DecisionRecord) -> None:
    """Keep existing scores true after the record changes."""
    rollback = await db.scalar(
        select(RollbackAssessment.id).where(RollbackAssessment.decision_record_id == record.id)
    )
    if rollback:
        await _upsert_rollback(db, record.id, score_rollback_readiness(record.description))
    risk = await db.scalar(
        select(RiskAssessment.id).where(RiskAssessment.decision_record_id == record.id)
    )
    if risk:
        resources = await db.scalars(
            select(ChangedResource).where(ChangedResource.decision_record_id == record.id)
        )
        await _upsert_risk(
            db,
            record.id,
            score_risk(
                environment=record.environment,
                changed_resources=[
                    {"address": r.address, "resource_type": r.resource_type, "actions": r.actions}
                    for r in resources
                ],
                config_path=settings.risk_rules_path,
            ),
        )


async def add_deployment_event(
    db: AsyncSession,
    record_id: uuid.UUID,
    event: dict[str, Any],
) -> DecisionRecord:
    event = _fit(DeploymentEvent, _coerce_event_datetimes(event))
    if not await lock_record(db, record_id):
        raise LookupError(record_id)
    last = await db.scalar(
        select(DeploymentEvent)
        .where(
            DeploymentEvent.decision_record_id == record_id,
            DeploymentEvent.source == event["source"],
            DeploymentEvent.app_name == event.get("app_name"),
        )
        .order_by(DeploymentEvent.created_at.desc())
        .limit(1)
    )
    same = ("status", "revision", "environment")
    # Argo CD notifies repeatedly. A status that comes back after another one is kept.
    if last is None or any(getattr(last, k) != event.get(k) for k in same):
        db.add(DeploymentEvent(decision_record_id=record_id, **event))
        await db.commit()
    return await _detail(db, record_id)


async def correlate_incident(
    db: AsyncSession,
    incident: dict[str, Any],
) -> list[IncidentCorrelation]:
    """One link per record and incident, however many events the incident sends."""
    incident = {
        **incident,
        **_fit(
            IncidentCorrelation,
            {k: v for k, v in incident.items() if k not in ("started_at", "raw_payload")},
        ),
    }
    started_at = _parse_datetime(incident.get("started_at"))
    url, title = incident.get("incident_url"), incident["incident_title"]
    source = incident["incident_source"]
    matches = [
        func.lower(column) == str(incident[key]).lower()
        for column, key in (
            (DecisionRecord.service_name, "service_name"),
            (DecisionRecord.environment, "environment"),
        )
        if incident.get(key)
    ]
    if not matches:
        return []
    # Taken after the early return: a batch must not carry a lock into its next incident.
    await lock_key(db, f"incident:{source}:{url or title}")
    records = list(await db.scalars(select(DecisionRecord).where(or_(*matches))))
    same = [IncidentCorrelation.incident_source == source]
    if url:
        same.append(IncidentCorrelation.incident_url == url)
    # A PagerDuty URL names one incident. Other sources may reuse one dashboard URL.
    if not (url and source == "pagerduty"):
        same += [
            IncidentCorrelation.incident_title == title,
            IncidentCorrelation.started_at == started_at,
        ]
    known = {}
    # Without a URL or a start time, two incidents with one title cannot be told apart.
    if url or started_at:
        known = {
            c.decision_record_id: c
            for c in await db.scalars(select(IncidentCorrelation).where(*same))
        }
    correlations: list[IncidentCorrelation] = []
    for record in records:
        confidence = _incident_confidence(record, incident)
        if confidence is None:
            continue
        correlation = known.get(record.id)
        if correlation is None:
            correlation = IncidentCorrelation(
                decision_record_id=record.id,
                incident_source=source,
                incident_title=title,
                incident_url=url,
                service_name=incident.get("service_name"),
                environment=incident.get("environment"),
                severity=incident.get("severity"),
                started_at=started_at,
                correlation_reason=incident.get("correlation_reason"),
                confidence=confidence,
                raw_payload=incident.get("raw_payload"),
            )
            db.add(correlation)
        elif incident.get("severity") and correlation.severity != incident["severity"]:
            correlation.severity = incident["severity"]
        correlations.append(correlation)
    await db.commit()
    for correlation in correlations:
        await db.refresh(correlation)
    return correlations


async def add_learning_note(
    db: AsyncSession,
    record: DecisionRecord,
    note: str,
    author: str | None,
) -> DecisionRecord:
    db.add(LearningNote(decision_record_id=record.id, note=note, author=author))
    await db.commit()
    return await _detail(db, record.id)


async def _detail(db: AsyncSession, record_id: uuid.UUID) -> DecisionRecord:
    detail = await get_record_detail(db, record_id)
    if detail is None:
        raise RuntimeError("Decision record could not be loaded")
    return detail


async def _upsert_codeowners(
    db: AsyncSession, record_id: uuid.UUID, evidence: dict[str, Any]
) -> None:
    existing = await db.scalar(
        select(ApprovalEvidence)
        .where(
            ApprovalEvidence.decision_record_id == record_id,
            ApprovalEvidence.source == "github_codeowners",
        )
        .limit(1)
    )
    if existing is None:
        db.add(ApprovalEvidence(decision_record_id=record_id, **evidence))
        return
    for field, value in evidence.items():
        setattr(existing, field, value)


def _older(payload: dict[str, Any], previous: dict[str, Any] | None) -> bool:
    """Deliveries can arrive out of order."""
    new, old = (
        _parse_datetime(((p or {}).get("pull_request") or {}).get("updated_at"))
        for p in (payload, previous)
    )
    return bool(new and old and new < old)


def _fit(model: type, fields: dict[str, Any]) -> dict[str, Any]:
    """Third-party text longer than its column would fail the whole delivery on PostgreSQL."""
    out = dict(fields)
    for column in model.__table__.columns:
        value = out.get(column.name)
        if value is not None and isinstance(column.type, String) and not isinstance(
            column.type, Text
        ):
            out[column.name] = str(value)[: column.type.length]
        elif value is not None and isinstance(column.type, Text):
            out[column.name] = str(value)
    return out


async def dashboard_summary(db: AsyncSession) -> dict[str, int]:
    return {
        "decision_records": await _count(db, DecisionRecord),
        "changed_resources": await _count(db, ChangedResource),
        "deployment_events": await _count(db, DeploymentEvent),
        "incident_correlations": await _count(db, IncidentCorrelation),
    }


async def changed_resource_timeline(
    db: AsyncSession, limit: int, offset: int
) -> list[dict[str, Any]]:
    result = await db.execute(
        select(ChangedResource, DecisionRecord)
        .join(DecisionRecord, ChangedResource.decision_record_id == DecisionRecord.id)
        .order_by(ChangedResource.created_at.desc(), ChangedResource.id)
        .limit(limit)
        .offset(offset)
    )
    return [
        {
            "id": str(resource.id),
            "decision_record_id": str(record.id),
            "decision_record_title": record.title,
            "address": resource.address,
            "resource_type": resource.resource_type,
            "provider": resource.provider,
            "actions": resource.actions,
            "created_at": resource.created_at.isoformat(),
        }
        for resource, record in result.all()
    ]


def serialize_record(record: DecisionRecord) -> dict[str, Any]:
    return {
        "id": str(record.id),
        "title": record.title,
        "description": record.description,
        "environment": record.environment,
        "service_name": record.service_name,
        "repository": record.repository,
        "pr_number": record.pr_number,
        "pr_url": record.pr_url,
        "author": record.author,
        "commit_sha": record.commit_sha,
        "jira_issues": record.jira_issues or [],
        "status": record.status,
        "created_at": record.created_at.isoformat(),
        "updated_at": record.updated_at.isoformat(),
        "changed_resources": [
            _serialize_changed_resource(item) for item in record.changed_resources
        ],
        "risk_assessment": _serialize_risk(record.risk_assessment),
        "rollback_assessment": _serialize_rollback(record.rollback_assessment),
        "deployment_events": [
            _serialize_deployment_event(item) for item in record.deployment_events
        ],
        "incident_correlations": [
            serialize_incident(item) for item in record.incident_correlations
        ],
        "approval_evidence": [_serialize_approval(item) for item in record.approval_evidence],
        "learning_notes": [_serialize_learning_note(item) for item in record.learning_notes],
    }


async def _upsert_risk(
    db: AsyncSession,
    record_id: uuid.UUID,
    risk: dict[str, Any],
) -> None:
    existing = (
        await db.execute(
            select(RiskAssessment).where(RiskAssessment.decision_record_id == record_id)
        )
    ).scalar_one_or_none()
    if existing:
        existing.score = risk["score"]
        existing.severity = risk["severity"]
        existing.reasons = risk["reasons"]
        return
    db.add(RiskAssessment(decision_record_id=record_id, **risk))


async def _upsert_rollback(
    db: AsyncSession,
    record_id: uuid.UUID,
    rollback: dict[str, Any],
) -> None:
    existing = (
        await db.execute(
            select(RollbackAssessment).where(RollbackAssessment.decision_record_id == record_id)
        )
    ).scalar_one_or_none()
    if existing:
        existing.score = rollback["score"]
        existing.missing_items = rollback["missing_items"]
        existing.recommendations = rollback["recommendations"]
        return
    db.add(RollbackAssessment(decision_record_id=record_id, **rollback))


async def _count(db: AsyncSession, model: type) -> int:
    result = await db.execute(select(func.count()).select_from(model))
    return int(result.scalar_one())


def _incident_confidence(record: DecisionRecord, incident: dict[str, Any]) -> str | None:
    service_matches = bool(
        record.service_name
        and incident.get("service_name")
        and record.service_name.lower() == str(incident["service_name"]).lower()
    )
    env_matches = bool(
        record.environment
        and incident.get("environment")
        and record.environment.lower() == str(incident["environment"]).lower()
    )
    if service_matches and env_matches:
        return "likely"
    if service_matches or env_matches:
        return "possible"
    return None


def _coerce_event_datetimes(event: dict[str, Any]) -> dict[str, Any]:
    coerced = event.copy()
    coerced["event_time"] = _parse_datetime(coerced.get("event_time"))
    return coerced


def _parse_datetime(value: Any) -> datetime | None:
    if not value:
        return None
    if isinstance(value, datetime):
        return value
    if isinstance(value, str):
        try:
            parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
            # No offset means UTC, not whatever zone the server happens to be in.
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)
        except ValueError:
            return None
    return None


def _serialize_changed_resource(resource: ChangedResource) -> dict[str, Any]:
    return {
        "id": str(resource.id),
        "address": resource.address,
        "resource_type": resource.resource_type,
        "provider": resource.provider,
        "actions": resource.actions,
        "before_summary": resource.before_summary,
        "after_summary": resource.after_summary,
        "created_at": resource.created_at.isoformat(),
    }


def _serialize_risk(risk: RiskAssessment | None) -> dict[str, Any] | None:
    if risk is None:
        return None
    return {"score": risk.score, "severity": risk.severity, "reasons": risk.reasons}


def _serialize_rollback(rollback: RollbackAssessment | None) -> dict[str, Any] | None:
    if rollback is None:
        return None
    return {
        "score": rollback.score,
        "missing_items": rollback.missing_items,
        "recommendations": rollback.recommendations,
    }


def _serialize_deployment_event(event: DeploymentEvent) -> dict[str, Any]:
    return {
        "id": str(event.id),
        "source": event.source,
        "app_name": event.app_name,
        "environment": event.environment,
        "status": event.status,
        "revision": event.revision,
        "event_time": event.event_time.isoformat() if event.event_time else None,
        "created_at": event.created_at.isoformat(),
    }


def serialize_incident(incident: IncidentCorrelation) -> dict[str, Any]:
    return {
        "id": str(incident.id),
        "decision_record_id": str(incident.decision_record_id),
        "incident_source": incident.incident_source,
        "incident_title": incident.incident_title,
        "incident_url": incident.incident_url,
        "service_name": incident.service_name,
        "environment": incident.environment,
        "severity": incident.severity,
        "confidence": incident.confidence,
    }


def _serialize_learning_note(note: LearningNote) -> dict[str, Any]:
    return {
        "id": str(note.id),
        "note": note.note,
        "author": note.author,
        "created_at": note.created_at.isoformat(),
    }


def _serialize_approval(approval: ApprovalEvidence) -> dict[str, Any]:
    return {
        "id": str(approval.id),
        "source": approval.source,
        "owner": approval.owner,
        "approver": approval.approver,
        "required": approval.required,
        "approved": approval.approved,
        "reason": approval.reason,
    }
