#!/bin/sh
# Starts the built server with API_URL set only now, as Docker Compose and Helm
# do, and checks that the page shows what that API answers. Run it after the build.
set -eu
cd "$(dirname "$0")/.."
page=$(mktemp)
node -e 'require("http").createServer((q, r) => {
  r.setHeader("content-type", "application/json");
  r.end(q.url === "/api/v1/dashboard"
    ? JSON.stringify({ decision_records: 4137, changed_resources: 0, deployment_events: 0, incident_correlations: 0 })
    : "[]");
}).listen(18801, "127.0.0.1")' &
api=$!
API_URL=http://127.0.0.1:18801 HOSTNAME=127.0.0.1 PORT=18802 node .next/standalone/server.js &
web=$!
trap 'kill $api $web 2>/dev/null; rm -f "$page"' EXIT
curl -sSf --retry 20 --retry-delay 1 --retry-connrefused -o "$page" http://127.0.0.1:18802/
grep -q 4137 "$page" || { echo "The page does not show the number from API_URL" >&2; exit 1; }
echo "The page shows the number from API_URL"
