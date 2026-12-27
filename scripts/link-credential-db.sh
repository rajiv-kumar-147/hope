#!/usr/bin/env sh
# Link Hope to the read-only credential database on the same Dokku VPS.
# Run on the VPS as a sudo-capable user:
#   sudo sh scripts/link-credential-db.sh [app] [service] [database]
#
# This uses Dokku's private per-link Docker network. It does not expose
# PostgreSQL on a public host port and does not replace Hope's DATABASE_URL.

set -eu

APP="${1:-hope}"
SERVICE="${2:-unsecuredapikeys-db}"
DATABASE="${3:-unsecuredapikeys_db}"

if ! command -v dokku >/dev/null 2>&1; then
    echo "dokku is not installed or is not on PATH" >&2
    exit 1
fi

if ! dokku postgres:exists "$SERVICE" >/dev/null 2>&1; then
    echo "Postgres service '$SERVICE' does not exist" >&2
    exit 1
fi

dokku postgres:start "$SERVICE" >/dev/null

if dokku postgres:linked "$SERVICE" "$APP" >/dev/null 2>&1; then
    echo "'$SERVICE' is already linked to '$APP'."
    echo "Check: dokku postgres:app-links '$APP'"
    exit 0
fi

CURRENT="$(dokku config:get "$APP" CREDENTIALS_DATABASE_URL 2>/dev/null || true)"
if [ -n "$CURRENT" ]; then
    echo "'$APP' already has CREDENTIALS_DATABASE_URL configured." >&2
    echo "Refusing to overwrite it automatically." >&2
    echo "If it is the old 127.0.0.1 tunnel URL, run:" >&2
    echo "  dokku config:unset --no-restart '$APP' CREDENTIALS_DATABASE_URL" >&2
    echo "Then run this script again." >&2
    exit 2
fi

dokku postgres:link "$SERVICE" "$APP" \
    --env-var CREDENTIALS_DATABASE_URL \
    --database "$DATABASE"

echo "Private credential-database link created."
echo "PostgreSQL remains unexposed to the public network."
echo "Verify with: curl -fsS https://<hope-host>/api/ops/status"
