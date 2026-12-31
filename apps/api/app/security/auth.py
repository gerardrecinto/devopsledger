"""OIDC bearer tokens, roles and MFA. Tokens are verified with PyJWT, no custom crypto."""
from __future__ import annotations

import hashlib
import hmac
import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

import jwt
from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.db import get_db

ROLES = ("viewer", "contributor", "approver", "ingest", "auditor", "admin")
READ = ("viewer", "contributor", "approver", "auditor", "admin")
WRITE = ("contributor", "admin")
# Only asymmetric FIPS-approved algorithms. Never "none" or HMAC.
ALGORITHMS = ["RS256", "RS384", "PS256", "ES256", "ES384"]


@dataclass(frozen=True)
class Principal:
    subject: str
    roles: frozenset[str]
    names: frozenset[str]  # every identifier this person is known by


ANONYMOUS = Principal("anonymous", frozenset(ROLES), frozenset())


@lru_cache(maxsize=4)
def _jwks_client(url: str) -> jwt.PyJWKClient:
    return jwt.PyJWKClient(url, cache_keys=True, timeout=5)


def _signing_key(token: str) -> Any:
    if settings.oidc_jwks_file:
        kid = jwt.get_unverified_header(token).get("kid")
        keys = json.loads(Path(settings.oidc_jwks_file).read_text())["keys"]
        for key in keys:
            if key.get("kid") == kid:
                return jwt.PyJWK(key).key
        raise jwt.InvalidKeyError("unknown key id")
    return _jwks_client(settings.oidc_jwks_url).get_signing_key_from_jwt(token).key


def _claim(claims: dict[str, Any], path: str) -> Any:
    """Dotted paths work, such as Keycloak's realm_access.roles."""
    value: Any = claims
    for part in path.split("."):
        value = value.get(part) if isinstance(value, dict) else None
    return value


def verify_token(token: str) -> Principal:
    try:
        claims = jwt.decode(
            token,
            _signing_key(token),
            algorithms=ALGORITHMS,
            audience=settings.oidc_audience,
            issuer=settings.oidc_issuer,
            options={"require": ["exp", "iss", "aud", "sub"]},
        )
    except (jwt.PyJWTError, OSError, KeyError, ValueError) as err:
        raise HTTPException(401, "Invalid token", {"WWW-Authenticate": "Bearer"}) from err
    raw = _claim(claims, settings.oidc_roles_claim) or []
    roles = frozenset(raw.split() if isinstance(raw, str) else raw) & frozenset(ROLES)
    # Service accounts that can only ingest have no second factor to present.
    if settings.oidc_require_mfa and roles - {"ingest"} and not _used_mfa(claims):
        raise HTTPException(403, "Multi-factor authentication required")
    names = {claims.get(k) for k in ("sub", "preferred_username", "email")}
    return Principal(claims["sub"], roles, frozenset(n.lower() for n in names if n))


def _used_mfa(claims: dict[str, Any]) -> bool:
    accepted = {v.strip() for v in settings.oidc_mfa_acr.split(",") if v.strip()}
    return "mfa" in (claims.get("amr") or []) or claims.get("acr") in accepted


def _bearer(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    return token.strip() if scheme.lower() == "bearer" and token.strip() else None


def _check(principal: Principal, allowed: tuple[str, ...]) -> None:
    if not principal.roles & frozenset(allowed):
        raise HTTPException(403, f"Needs one of these roles: {', '.join(allowed)}")


def require(*allowed: str):
    """Dependency: the caller must hold one of these roles."""

    async def dependency(request: Request, db: AsyncSession = Depends(get_db)) -> Principal:
        if settings.auth_mode == "disabled":
            principal = ANONYMOUS
        else:
            token = _bearer(request)
            if not token:
                raise HTTPException(401, "Sign in required", {"WWW-Authenticate": "Bearer"})
            principal = verify_token(token)
            _check(principal, allowed)
        db.info["actor"] = principal.subject
        return principal

    return dependency


def _signature_ok(secret: str, body: bytes, header: str, prefix: str) -> bool:
    expected = prefix + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, part.strip()) for part in header.split(","))


def webhook(secret_name: str, header: str, prefix: str, source: str):
    """Dependency: accept a signed webhook, or a token with the ingest role."""

    async def dependency(request: Request, db: AsyncSession = Depends(get_db)) -> None:
        secret = getattr(settings, secret_name)
        signature = request.headers.get(header)
        if secret and signature is not None:
            body = await request.body()
            if not _signature_ok(secret.get_secret_value(), body, signature, prefix):
                raise HTTPException(401, "Bad webhook signature")
            db.info["actor"] = f"webhook:{source}"
            return
        # A configured secret means unsigned calls need a token, even with auth disabled.
        if secret and settings.auth_mode == "disabled":
            raise HTTPException(401, "Webhook signature required")
        await require("ingest", "admin")(request, db)

    return dependency
