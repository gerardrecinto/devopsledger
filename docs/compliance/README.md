# Security and compliance

DevOpsLedger records infrastructure changes. It can help with parts of CMMC, NIST, SOC 2 and FedRAMP work. It is not certified, attested or authorized against any of them.

These features are on the main branch. The 1.3.2 images don't have them, so build from source until the next release.

| Page | What's in it |
|---|---|
| [CMMC-LEVEL-2.md](CMMC-LEVEL-2.md) | All 110 requirements with a status |
| [CONTROL-MATRIX.md](CONTROL-MATRIX.md) | Every mapping with code, test, your part |
| [NIST-800-171.md](NIST-800-171.md), [NIST-800-53.md](NIST-800-53.md), [SOC2.md](SOC2.md) | Per framework (CSF 2.0 is in the matrix) |
| [FIPS.md](FIPS.md), [FEDRAMP.md](FEDRAMP.md), [ITAR.md](ITAR.md) | What we don't claim, and what you'd need |
| [SHARED-RESPONSIBILITY.md](SHARED-RESPONSIBILITY.md) | Software vs you |
| [SSP-TEMPLATE.md](SSP-TEMPLATE.md), [POAM-TEMPLATE.md](POAM-TEMPLATE.md) | Starting points |
| [Threat model](../security/THREAT-MODEL.md) | Threats, controls, what's left |
| [Air-gapped](../deployment/AIR-GAPPED.md), [GovCloud](../deployment/GOVCLOUD.md) | Deployment |

## Turn on sign-in

The default is `AUTH_MODE=disabled` so existing installs keep working. Anyone who can reach the API can then change records.

```bash
export AUTH_MODE=oidc
export OIDC_ISSUER=https://idp.example.com/realms/platform
export OIDC_AUDIENCE=devopsledger
export OIDC_JWKS_URL=https://idp.example.com/realms/platform/protocol/openid-connect/certs
export AUDIT_HMAC_KEY=$(openssl rand -hex 32)   # keep it in your secrets manager
docker compose -f deploy/docker-compose/docker-compose.yml up -d --build
```

The API refuses to start if one of these is missing.

| Role | Can |
|---|---|
| `viewer` | read |
| `contributor` | read, create and change records |
| `approver` | read, approve someone else's change |
| `ingest` | send events (service accounts, no MFA) |
| `auditor` | read, export and verify the audit log |
| `admin` | read, change, delete, export. Not approve |

Put roles in the `roles` claim, or point `OIDC_ROLES_CLAIM` at yours (`realm_access.roles` for Keycloak). People need `mfa` in `amr`, or an `acr` listed in `OIDC_MFA_ACR`.

The dashboard has no login of its own. Put an OIDC proxy in front that forwards the `Authorization` header.

Webhooks: set `GITHUB_WEBHOOK_SECRET` or `PAGERDUTY_WEBHOOK_SECRET` and the matching endpoint accepts signed calls.

## Check the audit log

```bash
curl -H "Authorization: Bearer $TOKEN" localhost:8000/api/v1/audit/verify
docker compose -f deploy/docker-compose/docker-compose.yml exec api python -m app.security.verify
```

Save the `head` value somewhere the database admin can't write. Pass it back as `expected_head` to catch removed events. To rotate the key, move the old one to `AUDIT_HMAC_OLD_KEYS`. Set the key before the first write: unsigned events fail verification once a key is set.

Retention: the app never deletes audit events, and has no retention setting. Export with `/api/v1/audit/export`.

## Verify the claims

```bash
python -m venv .venv && . .venv/bin/activate
pip install -r apps/api/requirements.txt
python scripts/compliance.py check
python scripts/compliance.py evidence evidence.json
```

CI runs the same and keeps `evidence.json` as a build artifact.
