# AWS GovCloud

A reference layout. It has not been deployed or tested by this project.

```mermaid
flowchart LR
  subgraph VPC[GovCloud VPC, private subnets]
    ALB[Internal ALB, TLS 1.2+] --> Proxy[OIDC proxy] --> Web[web] --> API
    Proxy --> API
    API -->|verify-full| RDS[(RDS PostgreSQL, KMS encrypted)]
  end
  SM[Secrets Manager + KMS] -.-> API
  ECR[ECR] -.-> VPC
```

- Check each AWS service's authorization level in the [services in scope list](https://aws.amazon.com/compliance/services-in-scope/).
- Build images from source and push to ECR.
- RDS: encryption with a customer managed KMS key, key rotation on, `rds.force_ssl=1`.
- API: `DB_SSL_MODE=verify-full` and `PGSSLROOTCERT` pointing at the RDS GovCloud CA bundle.
- Sync `DATABASE_URL` and `AUDIT_HMAC_KEY` from Secrets Manager into a Kubernetes Secret, then install with `--set secrets.create=false`.
- ElastiCache for Redis needs TLS and auth. The app doesn't use Redis yet.
