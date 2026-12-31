# Air-gapped

Nothing needs outbound internet at run time.

On a connected machine:

```bash
git clone https://github.com/gerardrecinto/devopsledger && cd devopsledger
docker compose -f deploy/docker-compose/docker-compose.yml build
docker compose -f deploy/docker-compose/docker-compose.yml pull postgres redis
docker save $(docker compose -f deploy/docker-compose/docker-compose.yml config --images) -o ledger-images.tar
sha256sum ledger-images.tar > ledger-images.tar.sha256
```

Carry the repo and both files across, then:

```bash
sha256sum --check ledger-images.tar.sha256
docker load -i ledger-images.tar
docker compose -f deploy/docker-compose/docker-compose.yml up -d --no-build
```

For sign-in without reaching the IdP's key URL, copy its JWKS to a file, add it as a volume on the `api` service and set `OIDC_JWKS_FILE`. Refresh the file when the IdP rotates keys. Your IdP still has to be inside the enclave to issue tokens.
