# Shared responsibility

| Area | Software | You |
|---|---|---|
| Sign-in | Verifies OIDC tokens, checks MFA claim | Run the IdP, enforce MFA, manage accounts |
| Access | Role per route | Assign and review roles |
| Approvals | Blocks self-approval | Gate deploys on approvals |
| Audit | Hash-chained log of writes, verify, export | Keep the key and head apart, retain, review, alert |
| Encryption in transit | TLS to the database when set | TLS in front of API, web and Redis |
| Encryption at rest | None | Database, volume and backup encryption, KMS keys |
| Secrets | Reads env or `/run/secrets` files, redacts plan secrets | Store and rotate secrets |
| Network | Optional NetworkPolicy | Firewalls, egress, segmentation |
| Vulnerabilities | CI scans | Deploy fixes, scan running hosts |
| Backup | Dump and restore scripts | Schedule, encrypt, test, off-site |
| Incidents | Links incidents to changes | Detect, respond, report |
| People, facilities, media | Nothing | All of it |
