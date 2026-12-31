#!/usr/bin/env bash
# Restore into an EMPTY database after checking the checksum.
# Use pg_dump and pg_restore from the server's major version: newer ones can fail to restore.
#   DATABASE_URL=postgresql://.../empty_db scripts/restore.sh FILE.dump
set -euo pipefail
: "${DATABASE_URL:?set DATABASE_URL}"
file=${1:?usage: restore.sh FILE.dump}
(cd "$(dirname "$file")" && sha256sum --check "$(basename "$file").sha256")
pg_restore --exit-on-error --no-owner --dbname="$DATABASE_URL" "$file"
echo "restored. Now run: python -m app.security.verify $(cat "$file.head")"
