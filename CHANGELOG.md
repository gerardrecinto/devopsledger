# Changelog

## Unreleased

- `GET /ready` returns 503 when the database is unreachable
- The record list and resource timeline return 500 rows by default (`limit` up to 1000, `offset`)
- A redelivered or updated pull request webhook now updates its record instead of adding another one. `ping` and other events create nothing
- A new Terraform plan replaces the record's resources, and sending the same plan twice adds nothing. Plans with sensitive values always count as new
- PagerDuty v3 webhooks now link incidents. One incident links to a record once
- CODEOWNERS follows GitHub's rules: last match wins, every owned file needs an owner's approval, and a later "changes requested" withdraws it. A new commit voids it
- `GET /api/v1/decision-records/{id}` returns the whole record, not just the summary fields
- Editing a record's environment or description rescores it
- Fixed 500s on long values, duplicate commit SHAs, bad IDs and writes racing a delete. Oversized values sent to the API are rejected with 422
- `make up` now reads the root `.env`. Before this it was ignored. If your Postgres volume was created with the default password, set `POSTGRES_PASSWORD=devopsledger` or change it in the database first.
- New site and dashboard styling. The dashboard says so when the API is down instead of showing zeros.

## Unreleased

- Opt-in OIDC sign-in with roles and MFA (`AUTH_MODE=oidc`)
- Approvals that need a second person
- Hash-chained audit log with verify and export (migration 0002)
- Terraform sensitive values redacted before storage
- Webhook signature checks, 5 MB request limit, security headers
- Helm: non-root, read-only filesystems, optional NetworkPolicy
- CI: Postgres, backup/restore, secret and config scans. Releases get SBOM and signatures
- Compliance matrix and docs

## v1.3.2 - Dashboard reads API_URL, web security updates

- The dashboard ignored `API_URL` in the Docker Compose and Helm setups and showed zeros, since the address was fixed when the image was built. It now reads `API_URL` when it starts, and CI starts the built app to check that.
- Web dependency security updates: `npm audit` went from 13 affected packages to 0.
- The API and worker images use Python 3.13.

## v1.3.1 - Web dependency CVE fixes

- `npm audit` flagged 6 high-severity CVEs in the web app: brace-expansion (DoS), js-yaml (quadratic CPU consumption), nanoid (infinite loop on bad input), postcss (path traversal via sourceMappingURL), and several Next.js advisories (SSRF, cache confusion, unauthenticated Server Function endpoint disclosure). `npm audit fix` resolved 4 of the 6 without touching package.json, just transitive lockfile bumps.
- The remaining 2 (sharp's inherited libvips CVEs) only resolve via a Next.js 15 to 16 major bump, which `npm audit fix --force` would do unprompted. Left that alone since a framework major version is a real breaking-change decision, not something to force through a dependency patch release.

## v1.3.0 - Learning notes + more null-tolerance fixes

- Added a learning notes endpoint (`POST /api/v1/decision-records/{id}/learning-notes`) so postmortem follow-ups can be attached to a decision record. The `LearningNote` model and table already existed but were never wired to a router or included in the record response; they're now created through the API and returned in `learning_notes` on the decision record detail payload.
- The GitHub PR parser 500'd when `pull_request`, `repository`, or `head` were sent as explicit `null` instead of omitted.
- The Terraform plan parser 500'd when `resource_changes` or a `change` block was `null`.
- The PagerDuty webhook parser 500'd when `events` was `null` instead of omitted or an empty list.
- The Argo CD ingest endpoint returned a 500 instead of a 404 when `decision_record_id` was not a valid UUID.

## v1.2.1 - Bugfix release

- Fixed PATCH on decision records: `null` for a nullable field (say, clearing a stale description) was silently dropped instead of clearing it. Explicitly nulling a required field like `title` now returns a 422 instead of attempting a broken write.
- The Argo CD ingest endpoint no longer 500s when a payload has `spec`, `status`, or `operationState` set to `null`: Argo notification templates do emit these as null in some states.
- Incident webhooks with a malformed `started_at` timestamp no longer crash the correlation pass; the timestamp is dropped and the incident still correlates.
- The release compose file defaulted to the 1.1.0 images even in the 1.2.0 package. It now defaults to the version it ships with.
- Release notes in the demo package are now generated from this changelog instead of repeating the same v1.1.0 marketing blurb on every release.
- The release workflow can be run manually with a version input; it cuts the tag itself instead of requiring a tag push.

## v1.2.0 - Hardening pass

- CI now actually lints (ruff) and gates on test failures instead of swallowing them with `|| true`. Added pip-audit and bandit as blocking checks, plus a web build job and a worker lint job: none of those ran before.
- Bumped fastapi to 0.139.0 / starlette to 1.3.1, fixing several starlette CVEs that were sitting unpatched in requirements.txt. Bumped pytest and pytest-asyncio to match.
- Fixed a moderate PostCSS XSS advisory pulled in transitively through Next.js by pinning postcss via npm overrides. Full test/build suite verified green after both bumps.
- API, web, and worker Dockerfiles now run as a non-root user instead of root. Verified each image builds and starts correctly under the new user.
- docker-compose.release.yml no longer publishes Postgres or Redis ports to the host: they were reachable from outside the Docker network by default, which contradicted the documented security model. The local dev compose file now binds them to 127.0.0.1 instead of 0.0.0.0.
- Added a real MIT LICENSE file: the README and badge claimed MIT but the repo had no license file.
- Corrected docs/security-model.md: it claimed decision records were "immutable, append-only" when the actual CRUD layer does in-place updates. Also updated the CI dependency-scanning line since it's no longer "planned."
- Fixed the Helm chart, which pointed at a nonexistent devopsledger/api Docker Hub image instead of the actual ghcr.io/gerardrecinto/devopsledger publish target. Bumped chart and appVersion to match this release.
- Replaced the README demo GIF, which was a marketing pitch-deck animation, with a real terminal recording of the API running end to end (health check, create a decision record, dashboard, list). Removed an unused second demo.gif that nothing referenced.
- Ran ruff --fix across the API codebase (57 findings, ordering/import-sort/UP017 datetime.UTC fixes): the configured linter had never actually been run in CI.

## v1.1.0 - Demo package release

- Publish API, web portal, and worker container images from release tags.
- Add a self-hosted demo package with Docker Compose, Helm chart, env reference, docs, and demo GIF.
- Document the API, web portal, and release bundle path for evaluators and operators.

## v1.0.0 - Initial release

- Initial Community Edition release with FastAPI API, Next.js web portal, worker, Docker Compose, Helm chart, and core operational-memory docs.
