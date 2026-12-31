# Threat model

```mermaid
flowchart LR
  U[People] -->|TLS| P[OIDC proxy / ingress]
  W[GitHub, PagerDuty, Argo CD] -->|signed webhook or token| P
  P --> Web[Dashboard]
  P --> API
  Web --> API
  I[Identity provider] -.keys.-> API
  API -->|TLS| DB[(PostgreSQL: records + audit chain)]
  K[HMAC key in secrets manager] -.-> API
```

| Threat | Control | What's left |
|---|---|---|
| Anonymous changes | OIDC, roles ([tests](../../apps/api/tests/test_security.py)) | Off by default |
| Forged token | Signature, issuer, audience, expiry; asymmetric only | Stolen tokens work until they expire |
| Forged webhook | HMAC signature | GitHub webhooks can be replayed |
| Self-approval | Approver can't be author or editor | Author match needs IdP name, email or subject to equal the recorded login. Two accounts defeat it |
| Faked CODEOWNERS evidence | Signed webhook or ingest token | It is only as honest as the sender |
| Deploy without approval | None | Gate it in your pipeline |
| Edited records or log | HMAC chain, trigger, row comparison | Attacker with the key and the database wins |
| Deleted newest events | Saved head hash | Only if you save it |
| Secrets in Terraform plans | Redacted before storage | Unmarked secrets with unusual names get through. Rows stored before this change still hold them |
| Secrets in other payloads | None | GitHub and incident payloads are stored as sent |
| Large request | 5 MB limit | No rate limiting |
| Compromised dependency or image | Pinned versions, scans, signed release with SBOM | Signing has not run on a release yet |
| Lost database | Backup and restore scripts | Scheduling and encryption are yours |

## Upgrading

If you loaded real Terraform plans before this change, `change_sources.raw_payload` and `changed_resources` may hold secrets in plain text. Rotate them and clean or drop those rows. Rows written before the audit log existed show up as `unaudited_rows`.
