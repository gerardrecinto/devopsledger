"""
GitHub webhook payload parser (Community Edition).

Parses incoming GitHub webhook JSON - no outbound GitHub API calls.
Extracts PR metadata for DecisionRecord ingestion and CODEOWNERS approval evidence.
"""
from __future__ import annotations

import re
from typing import Any

_JIRA_KEY_RE = re.compile(r"\b[A-Z][A-Z0-9]+-\d+\b")


def parse_pr_event(payload: dict[str, Any]) -> dict[str, Any]:
    """
    Parse a GitHub pull_request webhook payload.
    Returns DecisionRecord-compatible field dict.
    """
    pr = payload.get("pull_request") or {}
    repo = payload.get("repository") or {}
    head = pr.get("head") or {}
    return {
        "title": pr.get("title") or "",
        "description": pr.get("body"),
        "repository": repo.get("full_name"),
        "pr_number": pr.get("number"),
        "pr_url": pr.get("html_url"),
        "author": (pr.get("user") or {}).get("login"),
        "commit_sha": head.get("sha"),
        "environment": None,
        "jira_issues": parse_jira_issue_keys(pr.get("body") or ""),
    }


def parse_codeowners_review(review: dict[str, Any]) -> dict[str, Any]:
    """
    Parse a GitHub pull_request_review webhook payload.
    Returns ApprovalEvidence-compatible field dict.
    """
    state = review.get("state", "").upper()
    return {
        "source": "github_codeowners",
        "approver": (review.get("user") or {}).get("login"),
        "approved": state == "APPROVED",
        "reason": review.get("body"),
    }


def parse_jira_issue_keys(text: str | None) -> list[str]:
    if not text:
        return []
    return list(dict.fromkeys(_JIRA_KEY_RE.findall(text)))


def check_codeowners_approval(
    changed_files: list[str],
    codeowners_text: str | None,
    reviews: list[dict[str, Any]],
) -> dict[str, Any]:
    """Approved only when every owned file has an approval from one of its owners."""
    rules = _rules(codeowners_text or "")
    # GitHub's file list API returns objects. One unreadable entry means we cannot say who owns it.
    changed_files = [f.get("filename") if isinstance(f, dict) else f for f in changed_files]
    if not all(isinstance(f, str) for f in changed_files):
        changed_files = []
    owned = [owners for f in changed_files if (owners := _owners_of(f, rules))]
    # A reviewer's latest verdict counts. A later comment does not withdraw it.
    verdicts: dict[str, str] = {}
    for review in reviews:
        login = ((review.get("user") or {}).get("login") or "").lower()
        state = (review.get("state") or "").upper()
        if login and state != "COMMENTED":
            verdicts[login] = state
    approvers = [
        next((o for o in owners if verdicts.get(o.lstrip("@").lower()) == "APPROVED"), None)
        for owners in owned
    ]
    approved = bool(owned) and all(approvers)
    approver = approvers[0].lstrip("@") if approved else None
    missing = next((o for o, a in zip(owned, approvers) if a is None), None)

    return {
        "source": "github_codeowners",
        "owner": approver or (missing[0].lstrip("@") if missing else None),
        "approver": approver,
        "required": bool(owned),
        "approved": approved,
        "reason": "Matched CODEOWNERS approval" if approved else "No matching CODEOWNERS approval",
    }


def _rules(codeowners_text: str) -> list[tuple[re.Pattern[str], list[str]]]:
    rules = []
    for raw_line in codeowners_text.splitlines():
        parts = raw_line.split("#", 1)[0].split()
        if parts:
            rules.append((_compile(parts[0]), parts[1:]))
    return rules


def _compile(pattern: str) -> re.Pattern[str]:
    """CODEOWNERS globs: * stays in one directory, ** crosses them, a trailing / is a folder."""
    folder = pattern.endswith("/")
    body = pattern.strip("/")
    anchored = pattern.startswith("/") or "/" in body
    tokens = {"**/": "(?:.*/)?", "**": ".*", "*": "[^/]*", "?": "[^/]"}
    regex = "".join(
        tokens.get(part, re.escape(part)) for part in re.split(r"(\*\*/|\*\*|\*|\?)", body)
    )
    if folder:
        tail = "/.*"
    elif anchored and body.rsplit("/", 1)[-1] == "*":
        tail = ""  # docs/* covers direct children only
    else:
        tail = "(?:/.*)?"
    return re.compile(("" if anchored else "(?:.*/)?") + regex + tail)


def _owners_of(path: str, rules: list[tuple[re.Pattern[str], list[str]]]) -> list[str]:
    """The last matching line wins, and a line with no owners removes ownership."""
    return next((owners for regex, owners in reversed(rules) if regex.fullmatch(path)), [])
