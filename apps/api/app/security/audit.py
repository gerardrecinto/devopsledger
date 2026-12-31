"""Hash-chained audit log, written in the same transaction as the change it records.

With AUDIT_HMAC_KEY set each link is HMAC-SHA256, so someone with database access but
no key cannot rewrite history. Without a key it is plain SHA-256, which only catches
accidents. Removing the newest events leaves a valid shorter chain: save the head
hash outside the database and pass it back as expected_head.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event, insert, inspect, select, text
from sqlalchemy.orm import Session

from app.config import settings
from app.models.audit_event import AuditEvent
from app.models.base import Base

GENESIS = "0" * 64
_LOCK_ID = 0x6C656467  # one writer extends the chain at a time on PostgreSQL
_DIGEST_ONLY = {"raw_payload"}  # recorded as a digest, so the log doesn't copy payloads


def _plain(value: Any) -> Any:
    if isinstance(value, datetime):
        # SQLite drops the zone, PostgreSQL keeps it. Compare both as naive UTC.
        if value.tzinfo:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value.isoformat()
    return str(value) if isinstance(value, uuid.UUID) else value


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def snapshot(obj: Base) -> str:
    out = {}
    for column in inspect(obj).mapper.column_attrs:
        value = _plain(getattr(obj, column.key))
        if column.key in _DIGEST_ONLY and value is not None:
            value = "sha256:" + hashlib.sha256(_canonical(value).encode()).hexdigest()
        out[column.key] = value
    return _canonical(out)


def key_id(key: str | None) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:16] if key else "none"


def keyring() -> dict[str, str | None]:
    current = settings.audit_hmac_key.get_secret_value() if settings.audit_hmac_key else None
    old = settings.audit_hmac_old_keys
    keys = [current] + (old.get_secret_value().split(",") if old else [])
    return {key_id(k): k for k in keys}


def link(key: str | None, fields: dict[str, Any]) -> str:
    message = _canonical(
        [str(fields[k]) for k in ("seq", "prev_hash", "ts", "actor", "action", "entity",
                                  "entity_id", "record_id", "payload")]
    ).encode()
    if key:
        return hmac.new(key.encode(), message, hashlib.sha256).hexdigest()
    return hashlib.sha256(message).hexdigest()


def _record_id(obj: Base) -> uuid.UUID | None:
    if obj.__tablename__ == "decision_records":
        return obj.id
    return getattr(obj, "decision_record_id", None)


@event.listens_for(Session, "after_flush")
def _append(session: Session, _context: Any) -> None:
    changes = [("create", o) for o in session.new]
    changes += [
        ("update", o) for o in session.dirty if session.is_modified(o, include_collections=False)
    ]
    changes += [("delete", o) for o in session.deleted]
    changes = [(a, o) for a, o in changes if not isinstance(o, AuditEvent)]
    if not changes:
        return
    connection = session.connection()
    if connection.dialect.name == "postgresql":
        connection.execute(text("SELECT pg_advisory_xact_lock(:id)"), {"id": _LOCK_ID})
    table = AuditEvent.__table__
    last = connection.execute(
        select(table.c.seq, table.c.hash).order_by(table.c.seq.desc()).limit(1)
    ).first()
    seq, prev = (last.seq, last.hash) if last else (0, GENESIS)
    key = settings.audit_hmac_key.get_secret_value() if settings.audit_hmac_key else None
    rows = []
    for action, obj in changes:
        seq += 1
        row = {
            "seq": seq,
            "ts": datetime.now(UTC).isoformat(),
            "actor": session.info.get("actor", "system"),
            "action": action,
            "entity": obj.__tablename__,
            "entity_id": obj.id,
            "record_id": _record_id(obj),
            "payload": snapshot(obj),
            "prev_hash": prev,
            "key_id": key_id(key),
        }
        row["hash"] = prev = link(key, row)
        rows.append(row)
    connection.execute(insert(table), rows)


def verify(session: Session, expected_head: str | None = None) -> dict[str, Any]:
    """Recompute the chain, then compare live rows with the last thing the log says about them."""
    keys = keyring()
    keyed = settings.audit_hmac_key is not None
    problems: list[str] = []
    latest: dict[tuple[str, uuid.UUID], AuditEvent] = {}
    prev, count, seen_head = GENESIS, 0, expected_head in (None, GENESIS)
    for row in session.scalars(select(AuditEvent).order_by(AuditEvent.seq)):
        count += 1
        fields = {c.key: getattr(row, c.key) for c in inspect(AuditEvent).column_attrs}
        if row.seq != count:
            problems.append(f"event {count} is missing")
            count = row.seq
        if row.prev_hash != prev:
            problems.append(f"event {row.seq} does not follow the one before it")
        if row.key_id not in keys:
            problems.append(f"event {row.seq} was signed with an unknown key")
        elif keyed and keys[row.key_id] is None:
            problems.append(f"event {row.seq} is not signed")
        elif not hmac.compare_digest(link(keys[row.key_id], fields), row.hash):
            problems.append(f"event {row.seq} was altered")
        prev = row.hash
        seen_head = seen_head or row.hash == expected_head
        latest[(row.entity, row.entity_id)] = row
    if not seen_head:
        problems.append("expected head is not in the chain: events were removed or rewritten")

    unaudited = 0
    for mapper in Base.registry.mappers:
        model = mapper.class_
        if model is AuditEvent:
            continue
        live = set()
        for obj in session.scalars(select(model).execution_options(populate_existing=True)):
            live.add(obj.id)
            row = latest.get((model.__tablename__, obj.id))
            if row is None:
                unaudited += 1
            elif row.action == "delete":
                problems.append(f"{model.__tablename__} {obj.id} is back after being deleted")
            elif row.payload != snapshot(obj):
                problems.append(f"{model.__tablename__} {obj.id} changed outside the application")
        problems += [
            f"{entity} {entity_id} was removed outside the application"
            for (entity, entity_id), row in latest.items()
            if entity == model.__tablename__ and row.action != "delete" and entity_id not in live
        ]
    return {
        "ok": not problems,
        "events": count,
        "head": prev,
        "keyed": keyed,
        "unaudited_rows": unaudited,
        "problems": problems[:100],
    }
