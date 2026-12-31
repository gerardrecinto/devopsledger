"""
Terraform / OpenTofu plan JSON parser (Community Edition).

Parses `terraform show -json <planfile>` output to extract ChangedResource records.
No Terraform Cloud API calls — pure JSON transformation.
"""
from __future__ import annotations

from typing import Any

_SKIP_ACTIONS = frozenset({"no-op", "read"})
_STRIP_KEYS = frozenset({"tags_all", "timeouts"})
_HIDDEN = "(sensitive)"
# Catches secrets a provider forgot to mark sensitive.
_SECRET_NAMES = ("password", "secret", "token", "private_key", "access_key", "connection_string")


def redact(value: Any, marker: Any = None) -> Any:
    """Hide what Terraform marks sensitive, plus likely secrets."""
    if marker is True:
        return _HIDDEN
    if isinstance(value, dict):
        marks = marker if isinstance(marker, dict) else {}
        return {
            k: _HIDDEN
            if v not in (None, "") and not isinstance(v, bool)
            and any(n in k.lower() for n in _SECRET_NAMES)
            else redact(v, marks.get(k))
            for k, v in value.items()
        }
    if isinstance(value, list):
        marks = marker if isinstance(marker, list) else []
        return [redact(v, marks[i] if i < len(marks) else None) for i, v in enumerate(value)]
    return value


def redact_plan(plan: dict[str, Any]) -> dict[str, Any]:
    """What gets stored. Variables, state and configuration are dropped: they hold secrets."""
    changes = []
    for change in plan.get("resource_changes") or []:
        block = change.get("change") or {}
        changes.append({
            **{k: change.get(k) for k in ("address", "type", "provider_name")},
            "change": {
                "actions": block.get("actions"),
                "before": redact(block.get("before"), block.get("before_sensitive")),
                "after": redact(block.get("after"), block.get("after_sensitive")),
            },
        })
    return {
        "format_version": plan.get("format_version"),
        "terraform_version": plan.get("terraform_version"),
        "resource_changes": changes,
    }


def parse_plan(plan: dict[str, Any]) -> list[dict[str, Any]]:
    """
    Parse a Terraform plan JSON object.
    Returns list of ChangedResource-compatible dicts.
    Skips no-op and read actions.
    """
    results = []
    for change in plan.get("resource_changes") or []:
        change_block = change.get("change") or {}
        actions: list[str] = change_block.get("actions") or []
        if not actions or set(actions) <= _SKIP_ACTIONS:
            continue

        provider = change.get("provider_name", "")
        if "/" in provider:
            provider = provider.rsplit("/", 1)[-1]

        results.append(
            {
                "address": change.get("address"),
                "resource_type": change.get("type", ""),
                "provider": provider or None,
                "actions": actions,
                "before_summary": _trim(
                    redact(change_block.get("before"), change_block.get("before_sensitive"))
                ),
                "after_summary": _trim(
                    redact(change_block.get("after"), change_block.get("after_sensitive"))
                ),
            }
        )
    return results


def _trim(state: dict[str, Any] | None) -> dict[str, Any] | None:
    if state is None:
        return None
    return {
        k: v
        for k, v in state.items()
        if k not in _STRIP_KEYS and not k.endswith("_sensitive")
    }
