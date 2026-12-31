#!/usr/bin/env bash
# Dump PostgreSQL with a checksum and the audit head. Store the output on encrypted storage.
#   DATABASE_URL=postgresql://... scripts/backup.sh OUTPUT_DIR
set -euo pipefail
: "${DATABASE_URL:?set DATABASE_URL}"
out=${1:?usage: backup.sh OUTPUT_DIR}
umask 077
mkdir -p "$out"
file="$out/devopsledger-$(date -u +%Y%m%dT%H%M%SZ).dump"
pg_dump --format=custom --no-owner --file="$file" "$DATABASE_URL"
(cd "$out" && sha256sum "$(basename "$file")" > "$(basename "$file").sha256")
psql "$DATABASE_URL" -Atc "SELECT hash FROM audit_events ORDER BY seq DESC LIMIT 1" > "$file.head"
echo "$file"
