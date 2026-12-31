from pathlib import Path
from typing import Literal

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    database_url: str = "postgresql://devopsledger:devopsledger@localhost:5432/devopsledger"
    # disable, prefer, allow, require, verify-ca or verify-full. Empty keeps the driver default.
    db_ssl_mode: str | None = None
    redis_url: str = "redis://localhost:6379"
    enable_docs: bool = True
    log_level: str = "info"
    environment: str = "development"
    risk_rules_path: str | None = None
    offline_mode: bool = True
    telemetry_enabled: bool = False

    # "disabled" keeps the old open API for local and trusted-network use.
    auth_mode: Literal["disabled", "oidc"] = "disabled"
    oidc_issuer: str | None = None
    oidc_audience: str | None = None
    oidc_jwks_url: str | None = None
    oidc_jwks_file: str | None = None  # for air-gapped installs
    oidc_roles_claim: str = "roles"
    oidc_require_mfa: bool = True
    oidc_mfa_acr: str = ""  # comma separated acr values that also count as MFA

    audit_hmac_key: SecretStr | None = None
    audit_hmac_old_keys: SecretStr | None = None  # comma separated, verify only

    github_webhook_secret: SecretStr | None = None
    pagerduty_webhook_secret: SecretStr | None = None
    max_body_bytes: int = 5 * 1024 * 1024

    model_config = SettingsConfigDict(
        env_file=".env",
        env_ignore_empty=True,
        env_file_encoding="utf-8",
        extra="ignore",
        # Mounted secret files, one per setting, such as /run/secrets/audit_hmac_key.
        secrets_dir="/run/secrets" if Path("/run/secrets").is_dir() else None,
    )

    @model_validator(mode="after")
    def _oidc_fails_closed(self) -> "Settings":
        if self.auth_mode == "disabled":
            return self
        missing = [
            name.upper()
            for name in ("oidc_issuer", "oidc_audience", "audit_hmac_key")
            if not getattr(self, name)
        ]
        if not (self.oidc_jwks_url or self.oidc_jwks_file):
            missing.append("OIDC_JWKS_URL or OIDC_JWKS_FILE")
        if missing:
            raise ValueError(f"AUTH_MODE=oidc needs: {', '.join(missing)}")
        if self.oidc_jwks_url and not self.oidc_jwks_url.startswith("https://"):
            raise ValueError("OIDC_JWKS_URL must be https")
        if len(self.audit_hmac_key.get_secret_value()) < 32:
            raise ValueError("AUDIT_HMAC_KEY must be at least 32 characters")
        return self


settings = Settings()
